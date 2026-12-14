"""4-Chain Contract Test Matrix for LP Terminal.

Verifies that all 4 chains (elysium, rh, solana, bnb) satisfy identical JSON contracts
between their native .mjs executors, Python engine adapters, auto-rule runner, and app.js.
"""
from __future__ import annotations

import os
import re
import subprocess
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import MagicMock, patch

os.environ.setdefault("LP_OFFLINE", "1")
os.environ.setdefault("LP_PRACTICE_MODE", "true")

REPO = Path(__file__).resolve().parents[2]


class TestFourChainContracts(unittest.TestCase):
    def test_cleanup_contract_all_four_chains(self):
        """Every chain's cleanup output MUST normalize tokens[].token to a non-empty string."""
        from lp_terminal import engines
        from lp_terminal.cli import load_chain_config
        import dlmm_terminal.node as d_node
        import rh_terminal.node as r_node

        # 1) Solana: cleanup.mjs emits `mint` with NO `token` and NO `symbol`
        sol_raw = {
            "ok": True,
            "mode": "send",
            "tokens": [
                {"mint": "7xKXtg2CW87d97TXJSDpbD5jBkheTqA83TZRuJosgAsU", "amount": 12.3, "status": "sold via jupiter", "cls": "sold"},
                {"mint": "EPjFWdd5AufqSSqeM2qN1xzybapC8G4wEGGkZwyTDt1v", "amount": 0.1, "status": "dust: left", "cls": "dust"},
            ],
            "closed": 1,
            "rentSol": 0.00204,
        }
        with patch.object(engines, "ensure_solana", return_value=(MagicMock(), {})), \
             patch.object(engines, "practice_mode", return_value=False), \
             patch.object(engines, "_sync_solana_env"), \
             patch.object(d_node, "trade_wallet", return_value={"ok": True, "pubkey": "4rEqgTestSolWallet"}), \
             patch.object(d_node, "run", return_value=sol_raw):
            res_sol = engines.execute_solana("cleanup", {}, "4rEqgTestSolWallet", load_chain_config("solana"))

        # 2) RH: cleanup.mjs emits EVM token items
        rh_eng = MagicMock()
        rh_eng.cleanup_list.return_value = [{"token": "0x1111111111111111111111111111111111111111", "symbol": "MRV"}]
        rh_raw = {"ok": True, "tokens": [{"token": "0x1111111111111111111111111111111111111111", "symbol": "MRV", "status": "sold"}]}
        with patch.object(engines, "ensure_rh", return_value=rh_eng), \
             patch.object(engines, "practice_mode", return_value=False), \
             patch.object(r_node, "trade_wallet", return_value={"ok": True, "address": "0xRHWallet"}), \
             patch.object(r_node, "run", return_value=rh_raw):
            res_rh = engines.execute_rh("cleanup", {}, "0xRHWallet", load_chain_config("rh"))

        # 3) BNB: bnb_v3.mjs cleanup output
        bnb_raw = {"ok": True, "tokens": [{"token": "0x2222222222222222222222222222222222222222", "symbol": "CAKE", "status": "sold"}]}
        with patch.object(engines, "practice_mode", return_value=False), \
             patch.dict(os.environ, {"BNB_PRIVATE_KEY": "0x" + "1" * 64}, clear=False), \
             patch.object(engines, "_run_bnb_node", return_value=bnb_raw):
            res_bnb = engines.execute_bnb("cleanup", {}, "0xBNBWallet", load_chain_config("bnb"))

        # 4) Elysium: cleanup output
        ely_eng = MagicMock()
        ely_eng.cleanup_list.return_value = []
        ely_eng.run_trade.return_value = {"ok": True, "tokens": [{"token": "0x3333333333333333333333333333333333333333", "status": "sold"}]}
        import elysium_terminal.node as e_node
        with patch.object(engines, "ensure_elysium", return_value=ely_eng), \
             patch.object(e_node, "trade_wallet", return_value={"ok": True, "address": "0xElyWallet"}):
            res_ely = engines.execute_elysium("cleanup", {}, "0xElyWallet", load_chain_config("elysium"), MagicMock())

        for name, res in [("solana", res_sol), ("rh", res_rh), ("bnb", res_bnb), ("elysium", res_ely)]:
            with self.subTest(chain=name):
                self.assertTrue(res.get("ok"), f"{name} cleanup failed: {res}")
                self.assertIsInstance(res.get("tokens"), list)
                self.assertGreater(len(res["tokens"]), 0)
                for tok in res["tokens"]:
                    self.assertIsInstance(tok.get("token"), str, f"{name} missing string `token`: {tok}")
                    self.assertTrue(len(tok["token"]) >= 8, f"{name} short `token`: {tok}")
                    self.assertTrue(tok.get("status"), f"{name} missing `status`: {tok}")

    def test_reenter_and_flip_newid_contract_and_auto_rearm(self):
        """Live reenter/flip on Solana, RH, and BNB MUST return newId so auto.run_once re-arms cleanly."""
        from lp_terminal import engines
        from lp_terminal.cli import load_chain_config
        from lp_terminal.core import auto
        import dlmm_terminal.node as d_node
        import rh_terminal.node as r_node

        # Solana reenter & flip (native scripts do NOT emit `newId`)
        with patch.object(engines, "ensure_solana", return_value=(MagicMock(), {})), \
             patch.object(engines, "practice_mode", return_value=False), \
             patch.object(engines, "_sync_solana_env"), \
             patch.object(d_node, "trade_wallet", return_value={"ok": True, "pubkey": "4rEqgTestSolWallet"}), \
             patch.object(d_node, "run", return_value={"ok": True, "dryRun": False, "positions": ["NewSolPos1"]}):
            sol_re = engines.execute_solana("reenter", {"id": "sol-pool123", "pool": "Pool1234567890", "positions": ["OldPos1"]},
                                            "4rEqgTestSolWallet", load_chain_config("solana"))
            sol_fl = engines.execute_solana("flip", {"id": "sol-pool123", "pool": "Pool1234567890", "positions": ["OldPos1"], "to": "ask"},
                                            "4rEqgTestSolWallet", load_chain_config("solana"))

        # RH reenter & flip
        rh_eng = MagicMock()
        rh_eng.portfolio_of.return_value = {"rows": [{"id": "rh-pool1", "pool": "0xrhpool", "valueUsd": 500, "positions": [{"tokenId": 101}]}]}
        with patch.object(engines, "ensure_rh", return_value=rh_eng), \
             patch.object(engines, "practice_mode", return_value=False), \
             patch.object(r_node, "trade_wallet", return_value={"ok": True, "address": "0xRHWallet"}), \
             patch.object(r_node, "run", return_value={"ok": True, "dryRun": False, "positions": [102]}), \
             patch.object(engines, "record_rh_flip"):
            rh_re = engines.execute_rh("reenter", {"id": "rh-pool1", "pool": "0xrhpool", "ids": [101]},
                                       "0xRHWallet", load_chain_config("rh"))
            rh_fl = engines.execute_rh("flip", {"id": "rh-pool1", "pool": "0xrhpool", "ids": [101], "to": "ask"},
                                       "0xRHWallet", load_chain_config("rh"))

        # BNB reenter & flip (even if executor omits `positions`)
        with patch.object(engines, "practice_mode", return_value=False), \
             patch.dict(os.environ, {"BNB_PRIVATE_KEY": "0x" + "1" * 64}, clear=False), \
             patch.object(engines, "_run_bnb_node", return_value={"ok": True, "dryRun": False, "dex": "PancakeSwap v3", "positions": [9001]}), \
             patch.object(engines, "_record_bnb_open"):
            bnb_re = engines.execute_bnb("reenter", {"id": "bnb-pcs-v3-9000", "pool": "0xbnbpool", "ids": [9000]},
                                         "0xBNBWallet", load_chain_config("bnb"))
            bnb_fl = engines.execute_bnb("flip", {"id": "bnb-pcs-v3-9000", "pool": "0xbnbpool", "ids": [9000], "to": "ask"},
                                         "0xBNBWallet", load_chain_config("bnb"))

        for label, res in [
            ("solana:reenter", sol_re), ("solana:flip", sol_fl),
            ("rh:reenter", rh_re), ("rh:flip", rh_fl),
            ("bnb:reenter", bnb_re), ("bnb:flip", bnb_fl),
        ]:
            with self.subTest(case=label):
                self.assertTrue(res.get("ok"), f"{label} not ok: {res}")
                self.assertTrue(bool(res.get("newId")), f"{label} missing newId: {res}")

        # Verify auto.run_once re-arms cleanly using Solana's actual response shape
        with tempfile.TemporaryDirectory() as td:
            st = auto.Store(Path(td))
            st.set_global({"holdSec": 0, "reentryAbovePct": 5.0, "respectEntryCheck": False})
            st.set_rule("sol-pool123", {"above": "reentry"}, {"pool": "Pool1234567890", "symbol": "PUNCH"}, 900.0)
            row = {"id": "sol-pool123", "pool": "Pool1234567890", "symbol": "PUNCH", "state": "above",
                   "price": 1.10, "rangeMax": 1.00, "valueUsd": 400.0}
            auto.run_once(st, [row], False, 1000.0, lambda a, r, rw, d: sol_re)
            rule_after = st.view()["rules"].get(sol_re["newId"])
            self.assertIsNotNone(rule_after)
            self.assertEqual(rule_after["status"], "armed")
            self.assertNotIn("tidak kebaca", str(rule_after.get("msg") or ""))

    def test_async_trade_job_contract_all_four_chains(self):
        """All 4 chains support async job start + poll completion."""
        from lp_terminal import web

        for cid in ("elysium", "rh", "solana", "bnb"):
            with self.subTest(chain=cid):
                with patch.object(web, "run_trade_action", return_value={"ok": True, "chain": cid, "action": "cleanup", "tokens": []}):
                    started = web.start_trade_job(cid, "cleanup", {"async": True})
                    self.assertTrue(started["ok"] and started["pending"] and started["jobId"])
                    res = None
                    for _ in range(30):
                        st = web.get_trade_job(started["jobId"])
                        if not st.get("pending"):
                            res = st
                            break
                        time.sleep(0.01)
                    self.assertIsNotNone(res)
                    self.assertTrue(res["ok"])
                    self.assertEqual(res["chain"], cid)

    def test_js_and_mjs_syntax_and_no_unguarded_token_slice(self):
        """Static guardrail: all JS/MJS files parse cleanly and app.js has zero unguarded .token.slice calls."""
        app_js = (REPO / "lp_terminal/web/app.js").read_text(encoding="utf-8")
        bad = re.findall(r"\b[a-zA-Z_$][\w$]*\.token\.slice\(", app_js)
        self.assertEqual(bad, [], f"Unguarded .token.slice() found in app.js (breaks Solana mint objects): {bad}")

        targets = [
            REPO / "lp_terminal/web/app.js",
            REPO / "lp_terminal/web/multichain.js",
            *(REPO / "lp_terminal/executors/evm").glob("*.mjs"),
            *(REPO / "lp_terminal/executors/solana").glob("*.mjs"),
            *(REPO / "dlmm_terminal/executor").glob("*.mjs"),
            *(REPO / "elysium_terminal/executor").glob("*.mjs"),
            *(REPO / "rh_terminal/executor").glob("*.mjs"),
        ]
        for path in targets:
            with self.subTest(file=str(path.relative_to(REPO))):
                proc = subprocess.run(["node", "--check", str(path)], capture_output=True, text=True, timeout=15)
                self.assertEqual(proc.returncode, 0, f"node --check failed for {path}:\n{proc.stderr}")


if __name__ == "__main__":
    unittest.main()

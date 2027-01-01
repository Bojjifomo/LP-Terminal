"""Unit and HTTP integration tests for LP Terminal (core + adapters + web API)."""
from __future__ import annotations

import json
import tempfile
import threading
import unittest
import urllib.request
from http.server import ThreadingHTTPServer
from pathlib import Path

from lp_terminal import cli, web
from lp_terminal.adapters import base
from lp_terminal.core import auto, chains, feed, filters, journal, settings


class TestCore(unittest.TestCase):
    def test_chain_registry_and_config_overrides(self):
        self.assertEqual(chains.CHAIN_ORDER, ("elysium", "rh", "solana", "bnb"))
        self.assertEqual(chains.get_chain("bnb")["chainId"], 56)
        ely = cli.load_chain_config("elysium", overlay=False)
        rh = cli.load_chain_config("rh", overlay=False)
        sol = cli.load_chain_config("solana", overlay=False)
        self.assertEqual(ely["universe"]["quotes"], "USDC")
        self.assertEqual(rh["universe"]["quotes"], "USDG")
        self.assertEqual(sol["universe"]["quotes"], "USDC+SOL")
        self.assertEqual(sol["gates"]["minFeePctDay"], 2.74)

    def test_auto_trailing_and_breakeven(self):
        with tempfile.TemporaryDirectory() as td:
            st = auto.Store(Path(td))
            st.set_global({"holdSec": 0, "cooldownSec": 60, "maxPerDay": 5})
            r = {"id": "p1", "pool": "0x1", "symbol": "MEME", "state": "in", "pnlPct": 8.0, "valueUsd": 300}
            st.set_rule("p1", {"trailStart": 5, "trailDrop": 2, "beAt": 4}, r, 10)
            calls = []
            auto.run_once(st, [r], False, 100, lambda a, rl, rw, d: (calls.append(a), {"ok": True})[1])
            self.assertEqual(calls, [])
            rule = st.view()["rules"]["p1"]
            self.assertEqual((rule["peakPnlPct"], rule["trailStopPct"]), (8.0, 6.0))
            r_drop = {**r, "pnlPct": 5.8}
            auto.run_once(st, [r_drop], False, 200, lambda a, rl, rw, d: (calls.append(a), {"ok": True})[1])
            self.assertEqual(calls, ["exit"])
            self.assertEqual(st.view()["rules"]["p1"]["status"], "done")

    def test_filters_and_ping_and_clones(self):
        cfg = cli.load_chain_config("elysium", overlay=False)
        rows = [
            {"chain": "elysium", "pool": "0xa", "token": "0x1", "symbol": "FOO", "lpFeePct": 1.0,
             "tvlUsd": 25000, "mcapUsd": 500000, "ageHours": 24, "fees": {"1h": 57, "24h": 1300},
             "feePctDay": {"1h": 5.5, "24h": 5.2}, "vol": {"1h": 5700, "24h": 130000}, "chg": {"1h": 2.0, "6h": 0}, "txns": {}},
            {"chain": "elysium", "pool": "0xb", "token": "0x2", "symbol": "FOO", "lpFeePct": 1.0,
             "tvlUsd": 25000, "mcapUsd": 500000, "ageHours": 2, "fees": {"1h": 57, "24h": 1300},
             "feePctDay": {"1h": 5.5, "24h": 5.2}, "vol": {"1h": 5700, "24h": 130000}, "chg": {"1h": 2.0, "6h": 0}, "txns": {}},
            {"chain": "elysium", "pool": "0xc", "token": "0x3", "symbol": "LOWAPY", "lpFeePct": 1.0,
             "tvlUsd": 25000, "mcapUsd": 500000, "ageHours": 24, "fees": {"1h": 30, "24h": 700},
             "feePctDay": {"1h": 2.88, "24h": 2.8}, "vol": {"1h": 3000, "24h": 70000}, "chg": {"1h": 2.0, "6h": 0}, "txns": {}},
        ]
        base.mark_clones(rows)
        self.assertIsNone(rows[0].get("clone"))
        self.assertIsNotNone(rows[1].get("clone"))
        for r in rows:
            r["verdict"] = filters.evaluate(r, cfg, 1_700_000_000, size_usd=400)
        self.assertEqual(rows[0]["verdict"]["level"], "OPEN")
        ping = base.rank_ping(rows, cfg)
        # 0xb excluded (clone), 0xc excluded (< 4%/day minFeePctDay), only 0xa passes
        self.assertEqual([p["pool"] for p in ping], ["0xa"])

    def test_journal_multi_chain_review_and_csv(self):
        with tempfile.TemporaryDirectory() as td:
            d = Path(td)
            journal.record(d, {"ts": 1000, "chain": "elysium", "symbol": "AAA", "pnlUsd": 45, "pnlPct": 10.0, "flags": ["pool muda"]})
            journal.record(d, {"ts": 1001, "chain": "solana", "symbol": "BBB", "pnlUsd": -15, "pnlPct": -3.0, "flags": []})
            all_rev = journal.review(journal.load(d, "all"))
            self.assertEqual(all_rev["n"], 2)
            self.assertEqual(all_rev["pnlUsd"], 30.0)
            self.assertEqual(all_rev["winRatePct"], 50.0)
            self.assertIn("elysium", all_rev["chains"])
            self.assertIn("solana", all_rev["chains"])
            csv_txt = journal.to_csv(journal.load(d, "all"))
            self.assertIn("chain,symbol,pool", csv_txt)

    def test_settings_overlay_roundtrip(self):
        with tempfile.TemporaryDirectory() as td:
            p = Path(td) / "settings.json"
            base_cfg = cli.load_chain_config("elysium", overlay=False)
            ov = settings.save_overlay(p, base_cfg, {"trade.slippagePct": "2.5", "filterPreset": "strict"})
            self.assertEqual(ov["trade.slippagePct"], 2.5)
            self.assertEqual(ov["filterPreset"], "strict")
            applied = settings.apply(cli.load_chain_config("elysium", overlay=False), settings.load_overlay(p))
            self.assertEqual(applied["trade"]["slippagePct"], 2.5)
            self.assertEqual(applied["gates"]["minFeePctDay"], 2.74)


class TestWebServer(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        import os
        os.environ["LP_OFFLINE_TEST"] = "1"
        cls.tmp = tempfile.TemporaryDirectory()
        web.DATA = Path(cls.tmp.name)
        cli.DATA = Path(cls.tmp.name)
        web.ADAPTERS.clear()
        web.STORES.clear()
        web.init_runtime()
        cls.srv = ThreadingHTTPServer(("127.0.0.1", 0), web.Handler)
        cls.port = cls.srv.server_address[1]
        cls.th = threading.Thread(target=cls.srv.serve_forever, daemon=True)
        cls.th.start()

    @classmethod
    def tearDownClass(cls):
        cls.srv.shutdown()
        cls.srv.server_close()
        cls.tmp.cleanup()

    def _get(self, path: str):
        with urllib.request.urlopen(f"http://127.0.0.1:{self.port}{path}", timeout=5) as r:
            return r.status, r.read()

    def _post(self, path: str, body: dict):
        req = urllib.request.Request(
            f"http://127.0.0.1:{self.port}{path}",
            data=json.dumps(body).encode(),
            headers={"Content-Type": "application/json", "X-LP-Trade": "1"},
        )
        with urllib.request.urlopen(req, timeout=5) as r:
            return r.status, json.loads(r.read())

    def test_static_and_config_and_practice_trades(self):
        st, html = self._get("/")
        self.assertEqual(st, 200)
        self.assertIn(b"LP Terminal", html)
        self.assertIn(b"allOverview", html)
        self.assertIn(b"pfRadar", html)

        st, raw = self._get("/api/config")
        self.assertEqual(st, 200)
        cfg = json.loads(raw)
        self.assertEqual(cfg["order"], ["elysium", "rh", "solana", "bnb"])
        self.assertTrue(cfg["practice"])

        # Multi-chain overview aggregates all 3 chains
        st, raw = self._get("/api/overview")
        self.assertEqual(st, 200)
        ov = json.loads(raw)
        self.assertEqual(set(ov["byChain"].keys()), {"elysium", "rh", "solana", "bnb"})

        # Practice trade across all 3 chains logs to unified activity feed
        for cid in ("elysium", "rh", "solana"):
            st, res = self._post("/api/trade/swap", {"chain": cid, "token": "0x" + "1" * 40, "amount": "all", "slippage": 1})
            self.assertEqual(st, 200)
            self.assertTrue(res["ok"])
            self.assertTrue(res["dryRun"])

        st, raw = self._get("/api/activity?chain=all")
        act = json.loads(raw)
        self.assertEqual(len(act["items"]), 3)
        self.assertEqual({x["chain"] for x in act["items"]}, {"elysium", "rh", "solana"})

        # 1-click Auto Preset bundle (safe -> clear)
        st, res = self._post("/api/auto/preset", {"chain": "rh", "id": "rh-1", "preset": "safe", "symbol": "MEME"})
        self.assertEqual(st, 200)
        rl = res["auto"]["rules"]["rh-1"]
        self.assertEqual((rl["tp"], rl["trailStart"], rl["trailDrop"], rl["beAt"], rl["above"]), (10.0, 5.0, 2.0, 4.0, "reentry"))
        st, res = self._post("/api/auto/preset", {"chain": "rh", "id": "rh-1", "preset": "clear"})
        self.assertEqual(st, 200)
        self.assertNotIn("rh-1", res["auto"]["rules"])

        # Auto rule with trailing stop + breakeven merges cleanly
        st, res = self._post("/api/auto/rule", {"chain": "elysium", "id": "v4-1", "tp": 10, "trailStart": 5, "trailDrop": 2, "beAt": 4, "merge": True})
        self.assertEqual(st, 200)
        rl = res["auto"]["rules"]["v4-1"]
        self.assertEqual((rl["tp"], rl["trailStart"], rl["trailDrop"], rl["beAt"]), (10.0, 5.0, 2.0, 4.0))

    def test_normalize_rh_portfolio(self):
        from lp_terminal import engines
        norm = engines.normalize_rh_portfolio({"rows": [{"pool": "0xabcdef123456", "symbol": "MEME", "tokenIds": [10, 11]}],
                                               "balances": {"usdg": 2743.6, "eth": 0.00063}})
        self.assertEqual(norm["rows"][0]["quoteSymbol"], "USDG")
        self.assertEqual(norm["rows"][0]["posCount"], 2)
        self.assertEqual(norm["balances"]["usdc"], 2743.6)
        self.assertEqual(norm["balances"]["hype"], 0.00063)

    def test_import_env_merges_all_three_chains(self):
        from lp_terminal import import_env
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            ely = root / "ely.env"
            rh = root / "rh.env"
            dlmm = root / "dlmm.env"
            ely.write_text("ELYSIUM_WALLET=0x111\nELYSIUM_PRIVATE_KEY=0xaaa\nALCHEMY_API_KEY=alk1\nELYSIUM_TG_BOT_TOKEN=tg1\nELYSIUM_TG_CHAT_ID=99\n")
            rh.write_text("RH_WALLET=0x222\nRH_PRIVATE_KEY=0xbbb\nALCHEMY_API_KEY=alk2\n")
            dlmm.write_text("DLMM_WALLET=SolWallet123\nDLMM_PRIVATE_KEY=SolKey123\nSOLANA_RPC_URL=https://helius.example\n")
            res = import_env.import_all(root, {"elysium": ely, "rh": rh, "dlmm": dlmm})
            self.assertTrue(all(res["configured"].values()))
            parsed = import_env.parse_env(root / ".env")
            self.assertEqual(parsed["LP_PRACTICE_MODE"], "true")
            self.assertEqual(parsed["ELYSIUM_WALLET"], "0x111")
            self.assertEqual(parsed["ELYSIUM_ALCHEMY_KEY"], "alk1")
            self.assertEqual(parsed["RH_WALLET"], "0x222")
            self.assertEqual(parsed["RH_ALCHEMY_KEY"], "alk2")
            self.assertEqual(parsed["SOLANA_WALLET"], "SolWallet123")
            self.assertEqual(parsed["SOLANA_PRIVATE_KEY"], "SolKey123")
            self.assertEqual(parsed["TELEGRAM_BOT_TOKEN"], "tg1")

    def test_auto_claim_hybrid_triggers_and_guardrails(self):
        with tempfile.TemporaryDirectory() as td:
            st = auto.Store(Path(td))
            st.set_global({"claimCooldownSec": 1800, "claimMinSwapUsd": 3.0, "claimSkipNearExitPct": 0.5})
            base_row = {"id": "rh-mrv", "pool": "0x1", "symbol": "MRV", "quoteSymbol": "USDG",
                        "state": "in", "pnlPct": 2.0, "valueUsd": 1200, "feesUsd": 9.5, "feesQuote": 1.0}
            st.set_rule("rh-mrv", {"tp": 10, "claimMode": "claim_swap", "claimMinUsd": 12,
                                   "claimMaxTokenUsd": 8, "claimEveryHours": 6, "claimOnAbove": True}, base_row, now=1000)
            calls = []
            # Anti-dump trigger: total fee $9.5 < $12, but shitcoin fee = $8.5 >= $8 -> fires claim + swap!
            auto.run_once(st, [base_row], False, 1100, lambda a, rl, rw, d: (calls.append((a, d.get("swapToken"))), {"ok": True})[1])
            self.assertEqual(calls, [("claim", True)])
            rule = st.view()["rules"]["rh-mrv"]
            self.assertEqual((rule["status"], rule["claimCount"]), ("armed", 1))
            # Cooldown blocks immediate re-claim (1100 + 600 < 1100 + 1800)
            auto.run_once(st, [{**base_row, "feesUsd": 25.0}], False, 1700, lambda a, rl, rw, d: (calls.append((a, d.get("swapToken"))), {"ok": True})[1])
            self.assertEqual(len(calls), 1)
            # Smart skip near TP (PnL +9.7% vs TP +10% -> within 0.5%, skip separate claim)
            auto.run_once(st, [{**base_row, "feesUsd": 25.0, "pnlPct": 9.7}], False, 4000, lambda a, rl, rw, d: (calls.append((a, d.get("swapToken"))), {"ok": True})[1])
            self.assertEqual(len(calls), 1)
            # Above-range harvest after cooldown when fee >= $3
            auto.run_once(st, [{**base_row, "state": "above", "feesUsd": 4.0, "feesQuote": 3.5}], False, 4500, lambda a, rl, rw, d: (calls.append((a, d.get("swapToken"))), {"ok": True})[1])
            self.assertEqual(calls[-1], ("claim", False))  # shitcoin fee $0.5 < $3 minSwapUsd -> claim only, no dust swap

    def test_overview_reads_value_usd_and_trade_dispatch(self):
        from unittest.mock import patch
        from lp_terminal import engines, web
        fake_pf = {
            "elysium": {"rows": [{"id": "e1"}], "valueUsd": 1500.5, "feesUsd": 12.3, "pnlUsd": 40.0, "depositUsd": 1460.5, "balances": {}},
            "rh": {"rows": [{"id": "r1"}, {"id": "r2"}], "valueUsd": 2200.0, "feesUsd": 30.0, "pnlUsd": -10.0, "depositUsd": 2210.0, "balances": {}},
            "solana": {"rows": [], "netUsd": 300.0, "feesUsd": 5.0, "pnlUsd": 5.0, "depositUsd": 295.0, "balances": {}},
            "bnb": {"rows": [{"id": "b1"}], "valueUsd": 500.0, "feesUsd": 4.0, "pnlUsd": 12.0, "depositUsd": 488.0, "balances": {}},
        }
        with patch.object(web, "get_portfolio", side_effect=lambda cid, w="", force=False: fake_pf[cid]):
            ov = web.get_overview(force=False)
        self.assertAlmostEqual(ov["totalNetUsd"], 4500.5, places=2)
        self.assertEqual(ov["totalPosCount"], 4)
        self.assertAlmostEqual(ov["byChain"]["elysium"]["netUsd"], 1500.5, places=2)
        self.assertAlmostEqual(ov["byChain"]["rh"]["netUsd"], 2200.0, places=2)
        self.assertAlmostEqual(ov["byChain"]["bnb"]["netUsd"], 500.0, places=2)
        # Offline practice trade dispatch across all commands on all 4 chains
        for cid in ("elysium", "rh", "solana", "bnb"):
            for act in ("open", "close", "claim", "closeswap", "reenter", "flip", "swap", "cleanup"):
                res = web.run_trade_action(cid, act, {"id": "p1", "pool": "0x1", "symbol": "ICE", "usd": 100})
                self.assertTrue(res.get("ok"), f"{cid}:{act} failed: {res}")
        # Verify live (non-dryRun) trade clears _PF_CACHE cleanly without NameError
        web._PF_CACHE["elysium:0xabc"] = {"t": 9999999999, "rows": []}
        with patch.object(engines, "execute_elysium", return_value={"ok": True, "dryRun": False, "tx": "0x1"}):
            live_res = web.run_trade_action("elysium", "swap", {"token": "0x1", "symbol": "MONTRA"})
        self.assertTrue(live_res.get("ok"))
        self.assertNotIn("elysium:0xabc", web._PF_CACHE)
        # Offline ladder_plan returns structured error rather than crashing
        lp_res = engines.ladder_plan("elysium", {"pool": "0x1", "usd": 100}, web.load_chain_config("elysium"))
        self.assertFalse(lp_res.get("ok"))
        web.feed.clear()

    def test_solana_dlmm_normalization_and_ping_detection(self):
        from lp_terminal import engines, web
        from lp_terminal.adapters.base import rank_ping
        raw_row = {
            "pool": "PoolSol1234567890",
            "name": "WIF-SOL",
            "symbol": "WIF",
            "tokenMint": "MintWif11111111111111111111111111111111111",
            "binStep": 80,
            "baseFeePct": 0.8,
            "tvlUsd": 85000,
            "mcapUsd": 1500000,
            "priceUsd": 0.15,
            "poolAgeHours": 12.0,
            "volMcap24h": 1.2,
            "vol1h": 45000,
            "vol24": 1800000,
            "fees": {"1h": 360, "4h": 1200, "24h": 6500},
            "feePctDay": {"1h": 10.1, "4h": 8.4, "24h": 7.6},
            "chg5m": 0.5,
            "priceChg1h": 2.0,
            "priceChg6h": 4.0,
            "priceChg24h": 15.0,
            "solUsd": 150.0,
            "verdict": {"level": "OPEN", "score": 2, "reasons": [], "info": []},
        }
        norm = engines._normalize_dlmm_row(raw_row)
        self.assertEqual(norm["symbol"], "WIF")
        self.assertEqual(norm["mcapUsd"], 1500000)
        cfg = web.load_chain_config("solana")
        pinged = rank_ping([norm], cfg)
        self.assertEqual(len(pinged), 1)
        self.assertEqual(pinged[0]["pingRank"], 1)
        # Fast search matches by symbol without blocking
        hits = engines.solana_search("wif", [norm], cfg)
        self.assertEqual(len(hits), 1)
        self.assertEqual(hits[0]["pool"], "PoolSol1234567890")

    def test_realtime_activity_tasks_and_streaming_steps(self):
        from unittest.mock import patch
        from lp_terminal import engines, web
        from lp_terminal.core import feed
        from lp_terminal.adapters.solana import node as d_node

        # 1) Live ephemeral tasks in feed.recent()
        feed.task_start("pools:solana", "solana", "scan", "[SOL] Scan pools", detail="Ambil pool DLMM…")
        feed.task_update("pools:solana", "Memproses 77 pool…")
        snap = feed.recent("all")
        self.assertEqual(snap["activeTasks"], 1)
        self.assertEqual(snap["tasks"][0]["label"], "[SOL] Scan pools")
        self.assertEqual(snap["tasks"][0]["detail"], "Memproses 77 pool…")
        feed.task_end("pools:solana")
        self.assertEqual(feed.recent("all")["activeTasks"], 0)

        # 2) run_trade_action forwards on_step to execute_solana and streams steps into feed
        def _fake_sol(action, params, wallet, cfg, on_step=None):
            if on_step:
                on_step("Menjalankan open_ladder.mjs (5.00 SOL · 5 slice)…")
                on_step("slice 1/5 terkirim", hash_="5xSigTest", ok=True)
            return {"ok": True, "dryRun": False}

        with patch.object(engines, "execute_solana", side_effect=_fake_sol):
            res = web.run_trade_action("solana", "open", {"pool": "PoolPunch", "symbol": "PUNCH", "usd": 300})
        self.assertTrue(res["ok"])
        latest = feed.recent("solana")["items"][0]
        self.assertEqual(latest["status"], "done")
        self.assertEqual(len(latest["steps"]), 2)
        self.assertEqual(latest["steps"][1]["hash"], "5xSigTest")

        # 3) adapters.solana.node.run streams live non-JSON stdout/stderr lines via Popen before final JSON
        with tempfile.TemporaryDirectory() as td:
            script = Path(td) / "mock_exec.mjs"
            script.write_text(
                'console.log("step 1: building tx");\n'
                'console.error("step 2: confirming on-chain");\n'
                'console.log(JSON.stringify({ ok: true, sig: "abc123" }));\n',
                encoding="utf-8",
            )
            streamed: list[str] = []
            with patch.object(d_node, "EXECUTOR", Path(td)), patch.object(d_node, "ready", return_value=None):
                out = d_node.run("mock_exec.mjs", [], timeout=15, on_step=lambda m, **kw: streamed.append(m))
            self.assertTrue(out["ok"])
            self.assertEqual(out["sig"], "abc123")
            self.assertIn("step 1: building tx", streamed)
            self.assertIn("step 2: confirming on-chain", streamed)
        feed.clear()

    def test_rh_flip_ask_pnl_and_alerts_fix(self):
        from unittest.mock import patch
        from lp_terminal import engines
        with tempfile.TemporaryDirectory() as td:
            # the chain says that these NFTs were minted with only the token in them
            with patch.object(engines, "DATA", Path(td)), patch.object(engines, "_rh_minted_as_ask", return_value=True):
                # Simulate freshly flipped MRV Ask position where single_sided_quote gave $1772.56 instead of $943.96
                raw_pf = {
                    "rows": [{
                        "pool": "0xmrv", "symbol": "MRV", "state": "below", "heldHours": 0.1,
                        "amountQuote": 0.0, "amountToken": 12000.0,
                        "valueUsd": 943.96, "feesUsd": 0.0, "depositUsd": 1772.56,
                        "pnlUsd": -828.60, "pnlPct": -46.75,
                        "positions": [{"tokenId": 4453694}, {"tokenId": 4453695}, {"tokenId": 4453696}],
                        "events": [
                            {"kind": "alert", "rule": "pnl", "msg": "PnL -46.7%"},
                            {"kind": "alert", "rule": "converted", "msg": "lewat bawah"},
                        ],
                    }],
                    "balances": {"usdg": 4090.0, "eth": 0.0006},
                }
                norm = engines.normalize_rh_portfolio(raw_pf)
                row = norm["rows"][0]
                self.assertEqual(row["kind"], "ask")
                self.assertAlmostEqual(row["depositUsd"], 943.96, places=2)
                self.assertAlmostEqual(row["pnlUsd"], 0.0, places=2)
                self.assertAlmostEqual(row["pnlPct"], 0.0, places=2)
                self.assertEqual(row["events"], [])
                # Subsequent refresh when price rises (+$100 value + $15 fees) computes real PnL = +$115
                raw_pf["rows"][0].update(valueUsd=1043.96, feesUsd=15.0, heldHours=2.5)
                norm2 = engines.normalize_rh_portfolio(raw_pf)
                self.assertAlmostEqual(norm2["rows"][0]["pnlUsd"], 115.0, places=2)
                self.assertAlmostEqual(norm2["pnlUsd"], 115.0, places=2)

    def test_universal_depth_all_chains(self):
        from lp_terminal import engines
        # Tick-based (RH / BNB)
        d_rh = engines.depth_from_row({
            "tick": -20000,
            "positions": [
                {"tokenId": 1, "tickLower": -22000, "tickUpper": -21000, "liquidity": "3000"},
                {"tokenId": 2, "tickLower": -21000, "tickUpper": -20000, "liquidity": "1000"},
            ],
        })
        self.assertTrue(d_rh["ok"])
        self.assertEqual(len(d_rh["segments"]), 2)
        self.assertEqual(len(d_rh["ranges"]), 2)
        # Price-based (Solana DLMM)
        d_sol = engines.depth_from_row({"price": 0.15, "rangeMin": 0.10, "rangeMax": 0.20, "valueUsd": 500})
        self.assertTrue(d_sol["ok"])
        self.assertEqual(len(d_sol["segments"]), 1)
        self.assertTrue(d_sol["lo"] < d_sol["tick"] < d_sol["hi"])

    def test_auto_reentry_all_four_chains(self):
        import os
        from unittest.mock import patch
        from lp_terminal import engines, web
        from lp_terminal.core import auto

        # 1) abovePct fallback from priceUsd/rangeMax (RH, Solana, BNB)
        g = dict(auto.DEFAULT_GLOBAL, holdSec=60, reentryAbovePct=5.0, respectEntryCheck=False)
        rule = {**auto.clean_rule({"above": "reentry"}), "status": "armed", "outSince": 1000.0, "outSide": "above"}
        near = {"id": "sol-pool1", "state": "above", "price": 1.02, "rangeMax": 1.0, "valueUsd": 400.0}
        far = {"id": "sol-pool1", "state": "above", "price": 1.06, "rangeMax": 1.0, "valueUsd": 400.0}
        self.assertEqual(auto.decide(rule, near, g, 1100.0)["action"], "none")
        self.assertIn("+2.0%", auto.decide(rule, near, g, 1100.0)["reason"])
        self.assertEqual(auto.decide(rule, far, g, 1100.0)["action"], "reentry")

        # 2) the rule goes to newId across chains, turned off, & never gets stuck in 'running'
        with tempfile.TemporaryDirectory() as td:
            st = auto.Store(Path(td))
            st.set_global({"holdSec": 0, "reentryAbovePct": 5.0, "respectEntryCheck": False})
            st.set_rule("bnb-pcs-v3-10", {"above": "reentry"}, {"pool": "0xp", "symbol": "CAKE"}, 900.0)
            row = {"id": "bnb-pcs-v3-10", "pool": "0xp", "symbol": "CAKE", "state": "above",
                   "priceUsd": 2.20, "rangeMax": 2.00, "valueUsd": 500.0}
            done = auto.run_once(st, [row], False, 1000.0, lambda a, r, rw, d: {"ok": True, "dryRun": False, "newId": "bnb-pcs-v3-11"})
            self.assertEqual(len(done), 1)
            self.assertTrue(done[0]["ok"])
            rules = st.view()["rules"]
            self.assertNotIn("bnb-pcs-v3-10", rules)
            self.assertEqual(rules["bnb-pcs-v3-11"]["status"], "done")
            self.assertEqual(rules["bnb-pcs-v3-11"]["count"], 1)

            # Double-move safety: even if execute pre-moved old->new, auto.run_once still turns it off
            st.set_rule("v4-1", {"above": "reentry"}, {"pool": "0xe", "symbol": "HYPE"}, 1000.0)
            def _pre_move(a, r, rw, d):
                st.move("v4-1", "v4-2", {"lastFire": 2000.0})
                return {"ok": True, "dryRun": False, "newId": "v4-2"}
            auto.run_once(st, [{"id": "v4-1", "state": "above", "abovePct": 8.0, "valueUsd": 300.0}], False, 2000.0, _pre_move)
            self.assertEqual(st.view()["rules"]["v4-2"]["status"], "done")

        # 3) _resolve_auto_wallet finds Solana wallet even with only DLMM_PRIVATE_KEY
        from lp_terminal.adapters.solana import node as d_node
        web.init_runtime()
        with patch.dict(os.environ, {"DLMM_PRIVATE_KEY": "fakekey", "SOLANA_PRIVATE_KEY": "", "SOLANA_WALLET": ""}, clear=False), \
             patch.object(d_node, "trade_wallet", return_value={"ok": True, "pubkey": "4rEqgTestWallet"}):
            w, has_key = web._resolve_auto_wallet("solana")
        self.assertEqual(w, "4rEqgTestWallet")
        self.assertTrue(has_key)

    def test_solana_cleanup_and_async_trade_jobs(self):
        import time
        from unittest.mock import patch
        from lp_terminal import engines, web

        # 1) Solana cleanup.mjs emits `mint` without `token`; normalizer must expose `token`
        raw = {
            "ok": True,
            "mode": "send",
            "tokens": [
                {"mint": "So11111111111111111111111111111111111111112", "amount": 0.1, "status": "sold via jupiter", "cls": "sold"},
                {"mint": "PunchMint1111111111111111111111111111111111", "amount": 500, "status": "dust (< 0.005 SOL): left", "cls": "dust"},
            ],
            "closed": 2,
            "rentSol": 0.00408,
        }
        norm = engines._normalize_cleanup_result(raw)
        self.assertEqual(len(norm["tokens"]), 2)
        self.assertEqual(norm["tokens"][0]["token"], "So11111111111111111111111111111111111111112")
        self.assertEqual(norm["tokens"][1]["token"], "PunchMint1111111111111111111111111111111111")
        self.assertEqual(norm["closed"], 2)

        # 2) Async trade job returns pending immediately, then resolves to final result
        def _slow_trade(cid, action, params):
            time.sleep(0.05)
            return {"ok": True, "chain": cid, "action": action, "tokens": norm["tokens"]}

        with patch.object(web, "run_trade_action", side_effect=_slow_trade):
            started = web.start_trade_job("solana", "cleanup", {"async": True})
            self.assertTrue(started["ok"])
            self.assertTrue(started["pending"])
            jid = started["jobId"]
            self.assertTrue(bool(jid))

            res = None
            for _ in range(40):
                st = web.get_trade_job(jid)
                if not st.get("pending"):
                    res = st
                    break
                time.sleep(0.02)
            self.assertIsNotNone(res)
            self.assertTrue(res["ok"])
            self.assertEqual(res["action"], "cleanup")
            self.assertEqual(len(res["tokens"]), 2)

        # 3) Unknown jobId returns clean error
        miss = web.get_trade_job("nonexistent-job")
        self.assertFalse(miss["ok"])

    def test_solana_flip_bidask_tracking_and_http_contract(self):
        import tempfile
        from pathlib import Path
        from unittest.mock import patch
        from lp_terminal import engines

        with tempfile.TemporaryDirectory() as td:
            with patch.object(engines, "DATA", Path(td)):
                engines.record_solana_flip(["posAsk111", "posAsk222"], "ask", 350.0)
                flips = engines._load_solana_flips()
                self.assertEqual(flips["posAsk111"]["kind"], "ask")
                self.assertEqual(flips["posAsk222"]["depositUsd"], 350.0)

        code, data = self._post("/api/trade/flip?chain=solana", {"id": "sol-pool123", "to": "ask", "depositUsd": 350.0})
        self.assertEqual(code, 200)
        self.assertTrue(data["ok"])
        self.assertTrue(data.get("dryRun"))
        feed.clear()


if __name__ == "__main__":
    unittest.main()

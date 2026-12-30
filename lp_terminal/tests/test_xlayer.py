"""X Layer: Ink's engine loaded a second time for another chain. No network, no node, no keys."""
import json
import os
import re
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import patch

from ink_terminal import chain as ink_chain, engine as ink
from lp_terminal import web
from lp_terminal.cli import load_chain_config
from lp_terminal.core import chains, closed_history, evm_history, lptape, notify, payoff, preflight, rpc_switch, ta_range
from xlayer_terminal import alerts, chain, engine, preflight as gate

ROOT = Path(__file__).resolve().parents[2]
TOKEN, HOOK, WALLET = "0x" + "11" * 20, "0xe6962a9523ae386c231b195892f0c6cd478ae8ec", "0x" + "22" * 20
POOL = "0x" + "ab" * 32


def word(v: int) -> str:
    return f"{v & (2 ** 256 - 1):064x}"


class Base(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.dir = Path(tmp.name)
        web.init_runtime()
        env = patch.dict(os.environ, {"LP_OFFLINE": "1", "LP_PRACTICE_MODE": "true", "XLAYER_WALLET": WALLET, "XLAYER_RPC_URL": ""})
        for p in (env, patch.object(web, "DATA", self.dir), patch.object(engine, "DATA", self.dir), patch.object(ink, "DATA", self.dir), patch.object(engine, "_PAGES", {}), patch.object(engine.time, "sleep"),
                  patch.object(preflight, "_until", {}), patch.object(alerts, "_recent", {}), patch.object(engine, "load_env", lambda **k: None)):
            p.start()
            self.addCleanup(p.stop)
        self.cfg = load_chain_config("xlayer")

    def start(self, p):
        m = p.start()
        self.addCleanup(p.stop)
        return m

    def online(self, result=None, practice=False):
        self.start(patch.object(engine, "offline", return_value=False))
        self.start(patch.object(engine, "practice_mode", return_value=practice))
        self.start(patch.dict(os.environ, {"XLAYER_PRIVATE_KEY": "unit-test-only"}))
        return self.start(patch.object(engine, "run_ink", return_value=result))


class Registry(Base):
    def test_known_everywhere_and_apart_from_ink(self):
        self.assertIsNot(engine, ink)
        self.assertEqual((engine.CHAIN, ink.CHAIN, chain.C["wrappedNative"], ink_chain.C["wrappedNative"]),
                         ("xlayer", "ink", "0xe538905cf8410324e03a5a23c1c177a474d59b2b", "0x4200000000000000000000000000000000000006"))
        self.assertIs(type(web.ADAPTERS["xlayer"]), engine.InkAdapter)
        self.assertIs(type(web.ADAPTERS["ink"]), ink.InkAdapter)
        self.assertEqual((ta_range.NETWORKS["xlayer"], chains.CHAINS["xlayer"]["chainId"]), ("x-layer", 196))
        self.assertTrue("xlayer" in web.STORES and "xlayer" in payoff.GAS_ASSUMED and "xlayer" in closed_history.EVM)
        self.assertIn("XLAYER_RPC_URL", rpc_switch.choice("xlayer", 1))

    def test_data_of_the_two_chains_never_mixes(self):
        engine._save("tokens_seen.json", {TOKEN: {"symbol": "X"}})
        self.assertEqual((ink._load("tokens_seen.json", {}), (self.dir / "xlayer" / "tokens_seen.json").exists()), ({}, True))

    def test_executor_and_registry_name_the_same_contracts(self):
        text = (ROOT / "ink_terminal" / "executor" / "lib.mjs").read_text().lower()
        for cid in ("ink", "xlayer"):
            part = text[text.index(f'  {cid}: {{ id:'):]
            part = part[:part.index('\n  xlayer: {') if cid == "ink" else part.index("const picked")]
            for k in ("uniV3Factory", "uniV3Npm", "v4PositionManager", "usdcToken", "usdg", "usdt", "wrappedNative"):
                self.assertIn(chains.CHAINS[cid]["contracts"][k].lower(), part, f"{cid} {k}")
        for pool in evm_history.CHAINS["xlayer"].price_pools:
            self.assertIn(pool, text)

    def test_the_page_knows_the_chain(self):
        web_dir = ROOT / "lp_terminal" / "web"
        for name in ("app.js", "multichain.js", "phone.js", "pool_alerts.js", "net_journal.js", "review_source.js", "paper_arena.js", "index.html", "theme.css"):
            self.assertIn("xlayer", (web_dir / name).read_text(), name)


class Scan(Base):
    def rows(self, hook="0x" + "0" * 40, fee=20000):
        key = "0x" + word(0) + word(int(TOKEN, 16)) + word(fee) + word(200) + word(int(hook, 16))
        slot = "0x" + word(2 ** 96) + word(0) + word(0) + word(fee)

        def reply(url, body=None, **_):
            self.assertTrue(isinstance(body, list) is False or len(body) <= 10)
            if isinstance(body, dict):
                return {"result": {"number": "0x64", "timestamp": hex(int(time.time()))}}
            by = {chain.SEL["poolKeys"]: key, chain.SEL["getSlot0"]: slot, chain.SEL["decimals"]: "0x" + word(18), chain.SEL["totalSupply"]: "0x" + word(10 ** 27)}
            return [{"id": b["id"], "result": by[b["params"][0]["data"][:10]]} for b in body]
        item = {"attributes": {"address": POOL, "name": "TKN / OKB 2%", "pool_created_at": "2026-12-20T00:00:00Z", "base_token_price_usd": "0.001", "quote_token_price_usd": "87", "reserve_in_usd": "50000",
                               "volume_usd": {"m5": "10", "h1": "9000", "h6": "20000", "h24": "120000"}, "transactions": {}, "price_change_percentage": {"h24": "5"}},
                "relationships": {"base_token": {"data": {"id": "x-layer_" + TOKEN}}, "quote_token": {"data": {"id": "x-layer_" + chain.ZERO}}}}
        with patch.object(chain, "http_json", side_effect=reply):
            return engine._finish([engine._rows_gecko(item)], self.cfg, time.time())

    def test_an_okb_pool_gets_its_real_facts(self):
        r = self.rows()[0]
        self.assertEqual((r["chain"], r["symbol"], r["quoteSymbol"], r["lpFeePct"], r["lpBlocked"]), ("xlayer", "TKN", "OKB", 2.0, False))
        self.assertTrue(r["url"].startswith("https://www.geckoterminal.com/x-layer/pools/0x"))
        self.assertAlmostEqual(r["feePctDay"]["24h"], 4.8, places=2)

    def test_a_launchpad_pool_that_pays_lps_nothing_is_skipped(self):
        r = self.rows(HOOK, 0)[0]
        self.assertEqual((r["lpBlocked"], r["verdict"]["level"], r["lpFeePct"]), (True, "SKIP", 0))

    def test_only_geckoterminal_is_asked_and_a_429_gets_one_more_try(self):
        asked, answers = [], [OSError("HTTP Error 429"), {"data": []}]

        def http(url, **_):
            asked.append(url)
            got = answers.pop(0)
            if isinstance(got, Exception):
                raise got
            return got
        with patch.object(engine, "http_json", side_effect=http):
            engine._dex(TOKEN)
        self.assertEqual(len(asked), 2)
        self.assertTrue(all("geckoterminal.com/api/v2/networks/x-layer/tokens/" in u for u in asked))

    def test_logs_are_read_a_hundred_blocks_at_a_time(self):
        spans = []
        with patch.object(chain, "rpc", side_effect=lambda m, p, **k: spans.append((int(p[0]["fromBlock"], 16), int(p[0]["toBlock"], 16))) or [1]):
            self.assertEqual(len(chain.get_logs(["t"], 1000, 1249)), 3)
        self.assertEqual(sorted(spans), [(1000, 1099), (1100, 1199), (1200, 1249)])
        self.assertIn("drpc", chain.urls(logs=True)[0])

    def test_a_rate_limited_batch_is_asked_again(self):
        bad, good = [{"id": 0, "error": {"code": -32016, "message": "over rate limit"}}], [{"id": 0, "result": "0x01"}]
        with patch.object(chain, "http_json", side_effect=[bad, good]):
            self.assertEqual(chain.calls([(TOKEN, "0x")]), ["0x01"])


class Trades(Base):
    def static(self):
        key = {"currency0": chain.ZERO, "currency1": TOKEN, "fee": 20000, "tickSpacing": 200, "hooks": chain.ZERO}
        engine._save("pools_static.json", {"pools": {POOL: {"dex": "v4", "key": key, "t0": chain.ZERO, "t1": TOKEN, "ts": 200, "hooks": chain.ZERO},
                                                     "0x" + "cd" * 20: {"dex": "uni-v3", "t0": TOKEN, "t1": chain.C["wrappedNative"], "ts": 60, "fee": 0.3, "hooks": chain.ZERO}, "0x" + "ee" * 20: {"dex": None}}})

    def test_a_stop_loss_sale_is_told_every_pool_of_the_coin(self):
        self.static()
        run = self.online({"ok": True, "txs": []})
        engine.execute("closeswap", {"pool": POOL, "ids": ["7"]}, WALLET, self.cfg)
        args = run.call_args[0][0]
        pools = json.loads(args[args.index("--pools") + 1])
        self.assertEqual({p["pool"]: p["key"]["fee"] for p in pools}, {POOL: 20000, "0x" + "cd" * 20: 3000})
        engine.execute("close", {"pool": POOL, "ids": ["7"]}, WALLET, self.cfg)
        self.assertNotIn("--pools", run.call_args[0][0])

    def test_the_executor_is_started_for_this_chain_only(self):
        with patch.object(engine, "run_node", return_value={"ok": True}) as node, patch.object(ink, "run_node", return_value={"ok": True}) as other, patch.object(ink, "load_env", lambda **k: None), \
                patch.object(engine, "ETHERS", ROOT), patch.object(ink, "ETHERS", ROOT):
            engine.run_ink(["--action", "wallet"])
            ink.run_ink(["--action", "wallet"])
        self.assertEqual(node.call_args[0][0][2:4], ["--chain", "xlayer"])
        self.assertNotIn("--chain", other.call_args[0][0])

    def test_without_a_key_nothing_starts(self):
        self.start(patch.object(engine, "offline", return_value=False))
        self.start(patch.object(engine, "practice_mode", return_value=False))
        with patch.dict(os.environ, {"XLAYER_PRIVATE_KEY": "", "INK_PRIVATE_KEY": "unit-test-only"}), patch.object(engine, "run_ink") as run:
            res = engine.execute("open", {"pool": POOL, "usd": 100}, WALLET, self.cfg)
        self.assertIn("XLAYER_PRIVATE_KEY", res["error"])
        run.assert_not_called()

    def test_swap_quote_comes_from_the_executor(self):
        self.static()
        self.online({"ok": True, "amountIn": str(5 * 10 ** 18), "decimals": 18, "amountOut": "89000000", "lossPct": 1.2, "route": ["TKN", "OKB", "USDT0"]})
        q = web.ADAPTERS["xlayer"].swap_quote(WALLET, TOKEN, 50, 2)
        self.assertEqual((q["ok"], q["amount"], q["quote"], q["kyber"]["out"], round(q["kyber"]["min"], 2), q["belowPct"]), (True, 5.0, "USDT0", 89.0, 87.22, 1.2))

    def test_web_sends_x_layer_trades_and_alerts_to_x_layer(self):
        with patch.object(engine, "execute", return_value={"ok": True, "dryRun": True}) as mine, patch.object(ink, "execute") as other:
            web._dispatch("xlayer", "close", {"id": "x", "pool": POOL, "ids": ["1"]})
        self.assertTrue(mine.called and not other.called)
        with patch.object(notify, "_enqueue", return_value=True) as sent:
            self.assertTrue(web._alert("xlayer", "xlayer-v4-7", {"status": "partial", "txs": ["0x" + "a" * 64]}))
        self.assertIn("Chain: xlayer", sent.call_args[0][0])

    def test_gate_reads_x_layer_before_the_first_signature(self):
        with patch.object(gate.subprocess, "run") as run:
            run.return_value.stdout = json.dumps({"timestamp": int(time.time()), "tick": 5})
            self.assertIsNone(gate.gate("xlayer", POOL))
        self.assertEqual(run.call_args[0][0][-2:], ["--chain", "xlayer"])
        with patch.object(gate.subprocess, "run", side_effect=OSError()):
            self.assertFalse(gate.gate("xlayer", POOL)["ok"])
        self.assertGreater(preflight._until.get("xlayer", 0), 0)
        self.assertNotIn("ink", preflight._until)

    def test_tape_reads_in_small_steps(self):
        self.assertEqual(lptape._TAPE_CHAINS["xlayer"]["chunk"], 100)
        self.assertTrue(re.search("drpc", lptape._ink_rpcs("xlayer")[0]))

    def test_a_missing_piece_of_the_log_is_an_error_not_a_gap(self):
        def ask(rpcs, method, params, **_):
            if params[0]["fromBlock"] == hex(200):
                raise OSError("429")
            return [params[0]["fromBlock"]]
        with patch.object(lptape, "_evm_rpc_try", side_effect=ask), patch.object(lptape.time, "sleep"):
            self.assertEqual(lptape._evm_get_logs_chunked([], "0x", [], 0, 199, 100), ["0x0", "0x64"])
            with self.assertRaises(OSError):
                lptape._evm_get_logs_chunked([], "0x", [], 0, 299, 100)

    def test_the_journal_asks_the_nodes_that_can_answer(self):
        with patch.object(lptape, "_evm_get_logs_chunked", return_value=[]) as ask:
            web._cash_logs("xlayer", "0x", [], 1, 5000)
        self.assertEqual((ask.call_args.kwargs["chunk"], "drpc" in ask.call_args[0][0][0]), (100, True))
        first = evm_history.CHAINS["xlayer"].nodes[0]
        self.assertTrue("drpc" in first[0] and first[1] <= 3)


if __name__ == "__main__":
    unittest.main()

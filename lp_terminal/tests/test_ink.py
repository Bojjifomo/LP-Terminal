"""Ink chain: registry, pool facts, trades, gate, alerts and isolation. No network, no node, no keys."""
import json
import os
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import patch

from ink_terminal import alerts, chain as ink_chain, engine, preflight as gate
from lp_terminal import web
from lp_terminal.cli import load_chain_config
from lp_terminal.core import chains, lptape, notify, payoff, preflight, ta_range
from lp_terminal.import_env import build_merged

POOL = "0x" + "ab" * 32
TOKEN = "0x" + "11" * 20
WALLET = "0x" + "22" * 20
OPENED = {"ok": True, "dex": "Uniswap v4", "pool": POOL, "positions": ["7", "8"], "newId": "ink-v4-7", "txs": ["0x" + "a" * 64], "depositUsd": 100}


def word(v: int) -> str:
    return f"{v & (2 ** 256 - 1):064x}"


class Base(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.dir = Path(tmp.name)
        web.init_runtime()
        env = patch.dict(os.environ, {"LP_OFFLINE": "1", "LP_PRACTICE_MODE": "true", "INK_WALLET": WALLET})
        for p in (env, patch.object(web, "DATA", self.dir), patch.object(engine, "DATA", self.dir), patch.object(web, "_POOL_CACHE", {}), patch.object(web, "_PF_CACHE", {}),
                  patch.object(web, "_ARENA", {}), patch.object(preflight, "_until", {}), patch.object(alerts, "_recent", {}), patch.object(engine, "load_env", lambda **k: None)):
            p.start()
            self.addCleanup(p.stop)
        self.sent = self.start(patch.object(notify, "_enqueue", return_value=True))
        self.cfg = load_chain_config("ink")

    def start(self, p):
        m = p.start()
        self.addCleanup(p.stop)
        return m

    def online(self, result=None, practice=False):
        self.start(patch.object(engine, "offline", return_value=False))
        self.start(patch.object(engine, "practice_mode", return_value=practice))
        self.start(patch.dict(os.environ, {"INK_PRIVATE_KEY": "unit-test-only"}))
        return self.start(patch.object(engine, "run_ink", return_value=result))


class Registry(Base):
    def test_ink_joins_every_registry_without_changing_the_first_four(self):
        self.assertEqual(chains.ALL_CHAINS, (*chains.CHAIN_ORDER, "ink", "xlayer"))
        self.assertEqual(chains.CHAINS["ink"]["chainId"], 57073)
        self.assertIsInstance(web.ADAPTERS["ink"], engine.InkAdapter)
        self.assertIn("ink", web.STORES)
        self.assertEqual(ta_range.NETWORKS["ink"], "ink")
        self.assertIn("ink", payoff.GAS_ASSUMED)

    def test_ladder_top_is_a_distance_below_spot(self):
        self.assertEqual(ta_range.ladder_params("ink", -40, -5)["top"], 5)
        self.assertEqual(web._trade_setup("ink", "open", {"top": 5, "bottom": 40})["top"], 5)

    def test_env_import_keeps_ink_and_bnb_keys(self):
        merged = build_merged({}, {}, {}, {"INK_WALLET": WALLET, "BNB_WALLET": "x", "LP_WEB_PORT": "9000"})
        self.assertEqual((merged["INK_WALLET"], merged["BNB_WALLET"], merged["LP_WEB_PORT"]), (WALLET, "x", "9000"))

    def test_overview_counts_ink_in_totals(self):
        with patch.object(web, "get_portfolio", side_effect=lambda c, *a, **k: {"rows": [1], "valueUsd": 10.0, "walletUsd": 1.0}):
            ov = web.get_overview()
        self.assertEqual((ov["totalPosCount"], ov["totalNetUsd"]), (6, 60.0))
        self.assertEqual(ov["moreChains"]["ink"]["netUsd"], 10.0)
        self.assertNotIn("ink", ov["byChain"])


class PoolFacts(Base):
    def scan(self, *, hooks=0, fee=3000, slot_fee=0, swaps=(), src=TOKEN, alt=ink_chain.ZERO):
        """One v4 TOKEN/ETH pool through the real enrichment, with a fake chain."""
        key = "0x" + word(0) + word(int(TOKEN, 16)) + word(fee) + word(60) + word(hooks)
        slot = "0x" + word(2 ** 96) + word(-120) + word(0) + word(slot_fee)

        def calls(items, size=60):
            by = {ink_chain.SEL["poolKeys"]: key, ink_chain.SEL["getSlot0"]: slot, ink_chain.SEL["decimals"]: "0x" + word(9), ink_chain.SEL["totalSupply"]: "0x" + word(10 ** 15)}
            return [by.get(d[:10]) for _, d in items]
        raw = {"pool": POOL, "src": src, "alt": alt, "srcSymbol": "ABC" if src == TOKEN else "ETH", "altSymbol": "ETH" if src == TOKEN else "ABC", "srcUsd": 0.5 if src == TOKEN else 2000.0,
               "altUsd": 2000.0 if src == TOKEN else 0.5, "createdAt": time.time() - 7200, "tvlUsd": 50_000.0, "srcCap": None, "vol": {"5m": 0, "1h": 1000.0, "6h": 0, "24h": 20_000.0},
               "chg": {"5m": 1, "1h": 2, "6h": 3, "24h": 4}, "txns": {"h1": {"buys": 9, "sells": 1}, "h24": {"buys": 90, "sells": 10}}}
        with patch.object(ink_chain, "calls", calls), patch.object(ink_chain, "head", return_value=(1000, time.time())), patch.object(ink_chain, "rpc", return_value=list(swaps)):
            return engine._finish([raw], self.cfg, time.time())[0]

    def test_static_fee_is_the_real_fee(self):
        r = self.scan()
        self.assertEqual((r["symbol"], r["quoteSymbol"], r["lpFeePct"], r["tick"], r["decimals"], r["dex"]), ("ABC", "ETH", 0.3, -120, 9, "v4"))
        self.assertAlmostEqual(r["feePctDay"]["24h"], 0.12)
        self.assertEqual(r["mcapUsd"], 500_000.0)

    def test_zero_fee_pool_is_never_given_a_default_fee(self):
        r = self.scan(fee=0)
        self.assertEqual((r["lpFeePct"], r["fees"]["24h"], r["verdict"]["level"]), (0, 0, "SKIP"))

    def test_dynamic_fee_comes_from_the_latest_swap(self):
        logs = [{"topics": ["0x", POOL], "data": "0x" + "".join(word(x) for x in (1, 1, 1, 1, 1, f))} for f in (500, 1000)]
        self.assertEqual(self.scan(fee=0x800000, swaps=logs)["lpFeePct"], 0.1)
        self.assertEqual(self.scan(fee=0x800000)["lpFeePct"], 0.1)       # quiet pool keeps the last fee seen

    def test_hook_that_touches_liquidity_is_blocked(self):
        r = self.scan(hooks=0x144 | 0x200)
        self.assertTrue(r["lpBlocked"])
        self.assertEqual(r["verdict"]["level"], "SKIP")
        self.assertIn("hook", r["verdict"]["gatesFailed"][0])
        (self.dir / "ink" / "pools_static.json").unlink()
        self.assertFalse(self.scan()["lpBlocked"])

    def test_pair_listed_the_other_way_round_is_flipped(self):
        r = self.scan(src=ink_chain.ZERO, alt=TOKEN)
        self.assertEqual((r["symbol"], r["priceUsd"], r["quoteUsd"]), ("ABC", 0.5, 2000.0))
        self.assertEqual(r["txns"]["h1"], {"buys": 1, "sells": 9})
        self.assertIsNone(r["chg"]["24h"])

    def test_gecko_limit_keeps_the_last_list(self):
        item = {"attributes": {"address": POOL, "name": "ABC / ETH 1%"}, "relationships": {}}
        with patch.object(engine, "_PAGES", {}), patch.object(engine, "http_json", side_effect=[{"data": [item]}, OSError("429")]) as get:
            self.assertEqual([len(engine._gecko("p")), len(engine._gecko("p")), get.call_count], [1, 1, 1])
            engine._PAGES["p"] = (0.0, engine._PAGES["p"][1])
            self.assertEqual((len(engine._gecko("p")), get.call_count), (1, 2))


class Trades(Base):
    def test_practice_offline_never_reaches_node(self):
        with patch.object(engine, "run_node", side_effect=AssertionError("node")):
            for act in ("open", "tight-open", "close", "closeswap", "claim", "reenter", "flip", "swap", "cleanup"):
                self.assertTrue(web.run_trade_action("ink", act, {"pool": POOL, "usd": 10, "ids": ["1"], "token": TOKEN})["dryRun"], act)

    def test_practice_online_only_simulates(self):
        run = self.online({"ok": True, "dryRun": True}, practice=True)
        engine.execute("open", {"pool": POOL, "usd": 10}, WALLET, self.cfg)
        self.assertIn("--dry-run", run.call_args[0][0])

    def test_missing_key_is_a_clean_unsent_refusal(self):
        run = self.online({})
        with patch.dict(os.environ, {"INK_PRIVATE_KEY": ""}):
            r = engine.execute("open", {"pool": POOL, "usd": 10}, WALLET, self.cfg)
        self.assertEqual((r["ok"], r["sent"], run.called), (False, False, False))

    def test_open_and_flip_pass_the_exact_order(self):
        run = self.online(OPENED)
        engine.execute("open", {"pool": POOL, "usd": 100, "slices": 2, "top": 0, "bottom": 40}, WALLET, self.cfg)
        args = run.call_args[0][0]
        self.assertEqual([args[args.index(k) + 1] for k in ("--usd", "--slices", "--top", "--bottom")], ["100.0", "2", "0.0", "40.0"])
        engine.execute("flip", {"pool": POOL, "ids": ["7", "8"], "to": "ask"}, WALLET, self.cfg)
        args = run.call_args[0][0]
        self.assertEqual([args[args.index(k) + 1] for k in ("--ids", "--to", "--maxloss")], ["7,8", "ask", str(float(self.cfg["trade"]["maxLossPct"]))])

    def test_history_gives_deposit_claims_pnl_and_kind(self):
        self.online(OPENED)
        engine.execute("open", {"pool": POOL, "usd": 100}, WALLET, self.cfg)
        engine.run_ink.return_value = {"ok": True, "dex": "Uniswap v4", "claimedUsd": 6}
        engine.execute("claim", {"pool": POOL, "ids": ["7", "8"]}, WALLET, self.cfg)
        row = {"dex": "v4", "kind": "ladder", "valueUsd": 97.0, "feesUsd": 1.0, "positions": [{"tokenId": "7", "valueUsd": 50}, {"tokenId": "8", "valueUsd": 47}]}
        r = engine.with_history({"rows": [row]})["rows"][0]
        self.assertEqual((r["depositUsd"], r["claimedUsd"], r["pnlUsd"], r["pnlPct"]), (100, 6, 4, 4))
        same_id = {**row, "dex": "uni-v3", "positions": [{"tokenId": "7", "valueUsd": 97.0}]}
        self.assertEqual(engine.with_history({"rows": [same_id]})["rows"][0]["depositUsd"], 97.0)      # ids repeat across DEXes

    def test_broken_bookkeeping_never_changes_a_sent_trade(self):
        self.online(OPENED)
        with patch.object(engine, "_save", side_effect=RuntimeError("disk")):
            self.assertEqual(engine.execute("open", {"pool": POOL, "usd": 100}, WALLET, self.cfg), OPENED)

    def test_partial_portfolio_keeps_known_v4_ids(self):
        balances = {"usdc": 0, "hype": 0, "whype": 0}
        run = self.online({"ok": True, "rows": [], "v4TokenIds": ["5"], "partial": False, "balances": balances, "ethUsd": 2000})
        engine.portfolio(WALLET)
        run.return_value = {"ok": True, "rows": [], "v4TokenIds": ["6"], "partial": True, "balances": balances, "ethUsd": 2000}
        engine.portfolio(WALLET)
        engine.portfolio(WALLET)
        self.assertEqual(run.call_args[0][0][-1], "5,6")


class GateAndAlerts(Base):
    def live(self, action, result, probe=None, **params):
        with patch.object(web, "practice_mode", return_value=False), patch.object(ink_exec := web.ink, "execute", return_value=result) as ex, \
                patch.object(gate, "probe", return_value=probe or {"timestamp": time.time(), "tick": 1}):
            self.assertIs(ink_exec, engine)
            return web.run_trade_action("ink", action, {"pool": POOL, "id": "ink-v4-7", "ids": ["7"], **params}), ex

    def test_open_passes_the_gate_then_trades(self):
        r, ex = self.live("open", OPENED, usd=100)
        self.assertTrue(r["ok"] and ex.called)

    def test_stale_price_or_dead_rpc_stops_before_signing(self):
        r, ex = self.live("open", OPENED, probe={"timestamp": time.time() - 900, "tick": 1}, usd=1)
        self.assertEqual((r["reason"], r["sent"], ex.called), ("stale_snapshot", False, False))
        r, ex = self.live("open", OPENED, probe={"error": "429"}, usd=1)
        self.assertEqual((r["reason"], ex.called), ("rpc_429", False))
        r, ex = self.live("open", OPENED, usd=1)
        self.assertEqual((r["reason"], ex.called), ("rpc_circuit_open", False))
        self.assertNotIn("bnb", preflight._until)

    def test_close_is_never_held_by_the_open_gate(self):
        r, ex = self.live("close", {"ok": True, "txs": ["0x1"]}, probe={"error": "429"})
        self.assertTrue(r["ok"] and ex.called)

    def test_uncertain_trade_alerts_once_and_stays_on_ink(self):
        bad = {"ok": False, "sent": True, "requiresAttention": True, "hash": "0x" + "c" * 64, "error": "secret text"}
        r, _ = self.live("close", bad)
        self.assertTrue(r["requiresAttention"])
        text = self.sent.call_args[0][0]
        self.assertIn("Chain: ink", text)
        self.assertNotIn("secret text", text)
        self.assertFalse(alerts.critical("ink-v4-7", r))
        self.assertFalse((self.dir / "bnb" / "execution.json").exists())


class Tape(Base):
    def test_ink_tape_uses_quote_decimals_and_feeds_the_wallet_finder(self):
        self.start(patch.object(lptape, "_offline", return_value=False))
        lo, hi, liq = -200, 200, 10 ** 12
        log = {"topics": [lptape.T_MODIFY, POOL], "data": "0x" + word(lo) + word(hi) + word(liq) + word(0), "transactionHash": "0x" + "d" * 64, "blockNumber": "0x64", "logIndex": "0x0"}
        spans = []

        def rpc(rpcs, method, params, timeout=10):
            if method == "eth_getLogs":
                spans.append(int(params[0]["toBlock"], 16) - int(params[0]["fromBlock"], 16))
                return [log] if len(spans) == 1 else []
            return {"eth_blockNumber": hex(50_000), "eth_getTransactionByHash": {"from": WALLET}}[method]
        row = {"pool": POOL, "symbol": "ABC", "tick": 0, "quote": "0x" + "33" * 20, "quoteUsd": 1.0, "priceUsd": 1.0, "decimals": 6, "quoteDecimals": 6, "key": {"currency0": TOKEN}}
        with patch.object(lptape, "_evm_rpc_try", rpc):
            res = lptape._scan_bnb_tape(self.dir, POOL, 6, row, WALLET, cid="ink")
        self.assertLess(max(spans), 10_000)
        self.assertEqual((res["chain"], res["hours"], res["rows"][0]["me"]), ("ink", 6.0, True))
        self.assertAlmostEqual(res["addUsd"], 2 * liq * (1 - 1.0001 ** -100) / 1e6, delta=100)
        self.assertEqual(lptape.get_smart_wallets(self.dir, "ink")["totalWallets"], 1)


class Rewards(Base):
    def test_gauge_rewards_join_the_fees(self):
        rows = lambda: {"rows": [{"feesUsd": 1.0, "rewards": [{"token": "0xaa", "symbol": "xAERO", "amount": 10.0}]}, {"feesUsd": 2.0}]}
        pairs = [{"baseToken": {"address": "0xAA"}, "priceUsd": "0.4", "liquidity": {"usd": 900}}, {"baseToken": {"address": "0xAA"}, "priceUsd": "9", "liquidity": {"usd": 5}},
                 {"baseToken": {"address": "0xbb"}, "priceUsd": "7", "liquidity": {"usd": 9999}}]
        with patch.dict(engine._REWARD_PX, clear=True), patch.object(engine, "http_json", return_value=pairs) as web_read:
            for _ in range(2):
                res = rows()
                engine._price_rewards(res)
            self.assertEqual(([r["feesUsd"] for r in res["rows"]], res["rows"][0]["rewardUsd"], web_read.call_count), ([5.0, 2.0], 4.0, 1))
        with patch.dict(engine._REWARD_PX, clear=True), patch.object(engine, "http_json", side_effect=OSError):
            res = rows()
            engine._price_rewards(res)
        self.assertEqual((res["rows"][0]["feesUsd"], len(res["warnings"])), (1.0, 1))


if __name__ == "__main__":
    unittest.main()

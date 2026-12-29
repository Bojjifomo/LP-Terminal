"""Net result from the transactions themselves, and the total limits. Offline, with made-up chains."""
import json
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import patch

from lp_terminal import web
from lp_terminal.core import auto, cashbook, chains, limits
from lp_terminal.tests.test_arena_web import Base

ME, TOKEN = "0x" + "1" * 40, "0x" + "2" * 40
C = chains.CHAINS["rh"]["contracts"]
USDG, WETH = C["usdc"].lower(), C["wrappedNative"].lower()
word = lambda a: "0x" + str(a)[2:].rjust(64, "0")
H = lambda n: "0x" + f"{n:064x}"


def transfer(token, src, dst, n):
    return {"address": token, "topics": [cashbook.TRANSFER, word(src), word(dst)], "data": hex(n)}


class Node:
    """Receipts and balances of one EVM chain."""

    def __init__(self):
        self.tx, self.balance, self.old_state = {}, {}, True

    def add(self, n, native, logs=(), block=None, gas=0.001, value=0, status="0x1"):
        block = block or n * 10
        before = self.balance.get(max((b for b in self.balance if b < block), default=0), 10 ** 19)
        self.balance.setdefault(block - 1, before)
        self.balance[block] = self.balance.get(block, before) + round(native * 1e18)
        self.tx[H(n)] = {"receipt": {"transactionHash": H(n), "blockNumber": hex(block), "from": ME, "status": status, "gasUsed": hex(round(gas * 1e18)),
                                     "effectiveGasPrice": "0x1", "logs": list(logs)}, "tx": {"value": hex(round(value * 1e18))}}
        return H(n)

    def read(self, chain, method, params):
        if method == "eth_getTransactionReceipt":
            return (self.tx.get(params[0]) or {}).get("receipt")
        if method == "eth_getTransactionByHash":
            return self.tx[params[0]]["tx"]
        if method == "eth_getBalance":
            if not self.old_state:
                raise ValueError("missing trie node")
            return hex(self.balance[int(params[1], 16)])
        if method == "eth_call":
            return hex(6 if params[0]["to"] == USDG else 18)
        raise AssertionError(method)


class Book(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.dir, self.node, self.t = Path(tmp.name), Node(), time.time() - 7200

    def op(self, action, hashes, *, pid="p1", new=None, mark=None, strategy="", at=None, **params):
        self.t = at or self.t + 600
        with patch.object(cashbook.time, "time", return_value=self.t):
            cashbook.note(self.dir, "rh", action, {"id": pid if action != "open" else None, "pool": "0xPOOL", "symbol": "TOK", "token": TOKEN, **params},
                          {"ok": True, "hashes": hashes, **({"newId": new} if new else {}), **({"id": pid} if action == "open" else {})}, wallet=ME,
                          row={"tokenUsd": 2.0, **(mark or {})}, pf={"ethUsd": 2000.0}, strategy=strategy)

    def done(self):
        left = cashbook.settle(self.dir, self.node.read)
        return left, cashbook.journeys(self.dir)

    def test_open_reentry_close_is_one_journey(self):
        n = self.node
        self.op("open", [n.add(1, -0.001, [transfer(USDG, ME, "0x" + "9" * 40, 100_000000)])], strategy="Ladder 0 sampai -60%")
        self.op("reenter", [n.add(2, -0.001, [transfer(USDG, "0x" + "9" * 40, ME, 104_000000), transfer(USDG, ME, "0x" + "9" * 40, 104_000000)])], new="p2",
                mark={"feesUsd": 5, "ilUsd": -1, "depositUsd": 100})
        self.op("closeswap", [n.add(3, -0.001, [transfer(USDG, "0x" + "9" * 40, ME, 110_000000)])], pid="p2", mark={"feesUsd": 7, "ilUsd": -2, "depositUsd": 104})
        left, js = self.done()
        self.assertEqual((left, len(js)), (0, 1))
        j = js[0]
        self.assertAlmostEqual(j["netUsd"], 10 - 6)              # three times 0.001 ETH of gas
        self.assertEqual((j["inUsd"], j["feesUsd"], j["ilUsd"], j["gasUsd"], len(j["steps"]), j["exact"]), (100, 12, -3, 6, 3, True))
        self.assertAlmostEqual(j["netUsd"], j["feesUsd"] + j["ilUsd"] - j["gasUsd"] + j["restUsd"])
        got = cashbook.view(self.dir)
        self.assertEqual((got["n"], got["wins"], got["strategies"][0]["key"]), (1, 1, "Ladder 0 sampai -60%"))
        self.assertAlmostEqual(got["strategies"][0]["feeDayPct"], 12 / (100 / 24) * 100, places=1)

    def test_native_quote_counts_wrapped_once(self):
        wrap = [{"address": WETH, "topics": [cashbook.DEPOSIT, word(ME)], "data": hex(10 ** 17)}]
        mint = [transfer(WETH, "0x" + "0" * 40, ME, 10 ** 17)]
        for logs in (wrap, wrap + mint):
            flow = Node()
            tx = flow.add(1, -0.101, logs)
            got = cashbook.evm_flow("rh", ME, tx, flow.read)
            self.assertAlmostEqual(got["native"] + got["tokens"][WETH], -0.001)

    def test_unsold_tokens_and_their_later_sale(self):
        n = self.node
        self.op("open", [n.add(1, 0, [transfer(USDG, ME, TOKEN, 100_000000)], gas=0)])
        self.op("close", [n.add(2, 0, [transfer(USDG, TOKEN, ME, 60_000000), transfer(TOKEN, USDG, ME, 15 * 10 ** 18)], gas=0)])
        _, js = self.done()
        self.assertEqual((js[0]["leftUsd"], js[0]["netUsd"]), (30, -10))
        self.op("swap", [n.add(3, 0, [transfer(TOKEN, ME, USDG, 15 * 10 ** 18), transfer(USDG, TOKEN, ME, 25_000000)], gas=0)], pid=None)
        _, js = self.done()
        self.assertEqual((js[0]["leftUsd"], js[0]["netUsd"], len(js)), (0, -15, 1))

    def test_a_node_without_old_balances_says_estimate(self):
        self.node.old_state = False
        self.op("open", [self.node.add(1, -1.001, value=1)])
        self.op("close", [self.node.add(2, 1.1)])
        _, js = self.done()
        self.assertFalse(js[0]["exact"])

    def test_two_transactions_in_one_block(self):
        a, b = self.node.add(1, -0.5, block=50), self.node.add(2, -0.25, block=50)
        self.op("open", [a, b])
        _, js = self.done()
        self.assertAlmostEqual(-js[0]["netUsd"], 0.75 * 2000)

    def test_unknown_transaction_waits_and_is_not_counted(self):
        self.op("open", [H(77)])
        self.op("close", [H(78)])
        left, js = self.done()
        self.assertEqual((left, js[0]["waiting"], cashbook.view(self.dir)["n"], cashbook.view(self.dir)["waiting"]), (2, 2, 0, 1))
        self.assertEqual(cashbook.settle(self.dir, self.node.read, now=time.time() + 2 * 86400), 0)
        self.assertFalse(cashbook.journeys(self.dir)[0]["exact"])

    def test_simulations_and_unsent_trades_are_not_written(self):
        for res in ({"ok": True, "dryRun": True, "hash": H(1)}, {"ok": True, "noop": True}, {"ok": False, "sent": False}):
            cashbook.note(self.dir, "rh", "open", {}, res, wallet=ME)
        self.assertEqual(cashbook.ops(self.dir), [])

    def test_a_position_from_before_uses_its_deposit(self):
        self.op("close", [self.node.add(1, 0, [transfer(USDG, TOKEN, ME, 90_000000)], gas=0)], mark={"depositUsd": 100, "heldHours": 48, "feesUsd": 3})
        _, js = self.done()
        self.assertEqual((js[0]["netUsd"], js[0]["exact"], round(js[0]["capDays"])), (-10, False, 200))

    def test_gauge_reward_counts_at_its_price(self):
        reward = "0x" + "7" * 40
        self.op("open", [self.node.add(1, 0, [transfer(USDG, ME, TOKEN, 100_000000)], gas=0)])
        self.op("close", [self.node.add(2, 0, [transfer(USDG, TOKEN, ME, 99_000000), transfer(reward, TOKEN, ME, 10 * 10 ** 18)], gas=0)],
                mark={"rewards": [{"token": reward, "priceUsd": 0.4}]})
        _, js = self.done()
        self.assertAlmostEqual(js[0]["netUsd"], 3)

    def test_solana_amounts(self):
        tx = {"slot": 5, "transaction": {"message": {"accountKeys": [{"pubkey": "me"}, {"pubkey": "x"}]}}, "meta": {
            "err": None, "fee": 5000, "preBalances": [3 * 10 ** 9, 0], "postBalances": [2 * 10 ** 9, 0],
            "preTokenBalances": [{"mint": "T", "owner": "me", "uiTokenAmount": {"amount": "10", "decimals": 1}}],
            "postTokenBalances": [{"mint": "T", "owner": "me", "uiTokenAmount": {"amount": "35", "decimals": 1}}, {"mint": "T", "owner": "x", "uiTokenAmount": {"amount": "9", "decimals": 1}}]}}
        got = cashbook.sol_flow("me", "s", lambda *a: tx)
        self.assertEqual((got["native"], got["tokens"], got["gas"]), (-1.0, {"T": 2.5}, 5e-6))


class Outside(Book):
    ROW = {"id": "p1", "pool": "0x" + "a" * 64, "symbol": "TOK", "token": TOKEN, "valueUsd": 95.0, "depositUsd": 100.0, "feesUsd": 2.0, "positions": [{"tokenId": "7"}]}

    def look(self, now, rows, **kw):
        return cashbook.seen(self.dir, "rh", ME, {"rows": rows, "ethUsd": 2000.0, **kw}, now=now)

    def test_closed_in_another_app(self):
        t = time.time() - 3600
        self.look(t, [self.ROW])
        self.assertEqual(self.look(t + 60, [], partial=True) + self.look(t + 60, []) + self.look(t + 300, []), [])
        found = self.look(t + 700, [])
        self.assertEqual([f["outside"] for f in found], [True])
        self.assertEqual(self.look(t + 800, []), [])
        tx = self.node.add(5, 0, [transfer(USDG, TOKEN, ME, 97_000000)], gas=0)
        base = self.node.read

        def read(chain, method, params):
            if method == "eth_blockNumber":
                return hex(5000)
            if method == "eth_getBlockByNumber":
                return {"timestamp": hex(int(t + 700 - (5000 - int(params[0], 16))))}
            return base(chain, method, params)

        def logs(chain, address, topics, start, end):
            if topics[0] != cashbook.MODIFY:
                return []
            self.assertTrue(4000 < start < 5000 and topics[1] == self.ROW["pool"])
            return [{"transactionHash": tx, "blockNumber": "0x32", "data": "0x" + "0" * 192 + f"{7:064x}"}, {"transactionHash": H(9), "blockNumber": "0x33", "data": "0x" + "0" * 192 + f"{8:064x}"}]
        cashbook.record_outside(self.dir, found, read, logs)
        _, js = self.done()
        self.assertEqual((js[0]["outside"], js[0]["netUsd"], js[0]["steps"][0]["hashes"]), (True, -3, [tx]))

    def test_history_not_found_uses_the_last_value(self):
        self.look(1000, [self.ROW])
        found = self.look(2000, [])
        cashbook.record_outside(self.dir, found, lambda *a: (_ for _ in ()).throw(OSError()), None)
        j = cashbook.journeys(self.dir)[0]
        self.assertEqual((j["netUsd"], j["exact"]), (-3, False))

    def test_own_close_is_not_outside(self):
        t = time.time()
        self.look(t, [self.ROW])
        self.op("close", [H(3)], at=t + 5)
        self.assertEqual(self.look(t + 900, []), [])


class Limits(unittest.TestCase):
    def test_what_is_stopped(self):
        no = lambda action, usd, deployed, today, **rules: limits.refusal(limits.clean(rules), action, {"usd": usd}, deployed, today)
        self.assertIsNone(no("open", 1e6, 1e6, -1e6))                                    # off
        self.assertIn("Sisa jatah $100", no("open", 200, 900, 0, maxDeployedUsd=1000)["error"])
        self.assertIsNone(no("open", 100, 900, 0, maxDeployedUsd=1000))
        self.assertIsNone(no("reenter", 0, 5000, 0, maxDeployedUsd=1000))                # moves capital, adds none
        for action in ("open", "tight-open", "reenter", "flip"):
            self.assertIn("batas harian", no(action, 1, 0, -50, maxLossDayUsd=50)["error"])
        for action in ("close", "closeswap", "claim", "swap", "cleanup"):
            self.assertIsNone(no(action, 1, 9e9, -9e9, maxLossDayUsd=1, maxDeployedUsd=1))

    def test_bad_numbers(self):
        for bad in ("x", -1, float("nan"), 1e9):
            with self.assertRaises(ValueError):
                limits.clean({"maxLossDayUsd": bad})

    def test_a_rule_waits_and_keeps_its_stop(self):
        with tempfile.TemporaryDirectory() as tmp:
            store, said = auto.Store(Path(tmp) / "rh"), []
            row = {"id": "p", "pool": "x", "symbol": "T", "state": "above", "abovePct": 50, "pnlPct": 3.0, "valueUsd": 100, "positions": [{"tokenId": "1"}]}
            store.set_global({"holdSec": 0, "cooldownSec": 0, "respectEntryCheck": False})
            store.set_rule("p", {"sl": 20, "above": "reentry"}, row, 1)
            for i in range(12):
                auto.run_once(store, [row], False, 1000 + 400 * i, lambda *a: limits.refusal({"maxLossDayUsd": 1}, "reenter", {}, 0, -5), said.append)
            rule = store.view()["rules"]["p"]
            self.assertEqual((rule["status"], rule["sl"]), ("armed", -20))
            self.assertLessEqual(sum("🎯" in s for s in said), 1)
            self.assertIn("batas harian", rule["msg"])


class Web(Base):
    def test_limit_stops_before_the_executor(self):
        limits.save(web.DATA, {"maxDeployedUsd": 100})
        with patch.object(web, "_dispatch") as go:
            got = web.run_trade_action("rh", "open", {"pool": "x", "usd": 101})
        go.assert_not_called()
        self.assertEqual(got["status"], "limit")

    def test_the_trade_writes_its_row(self):
        with patch.object(web, "_dispatch", return_value={"ok": True, "hash": H(4), "id": "new"}), patch.object(web, "practice_mode", return_value=False), \
                patch.object(web.preflight, "gate", return_value=None), patch.object(web.pending_open, "refusal", return_value=None):
            web.run_trade_action("rh", "tight-open", {"pool": "0xabc", "usd": 50, "widthPct": 2, "symbol": "TOK"})
        row = json.loads((web.DATA / "cash_ops.jsonl").read_text())
        self.assertEqual((row["strategy"], row["hashes"], row["ids"], row["usd"]), ("Tight 2%", [H(4)], ["new"], 50))


if __name__ == "__main__":
    unittest.main()

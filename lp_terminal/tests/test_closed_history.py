"""📊 Review: closed positions from the chain (Ink), Meteora (Solana) and the net journal. Offline."""
from __future__ import annotations

import json
import os
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

os.environ.setdefault("LP_OFFLINE", "1")
os.environ.setdefault("LP_PRACTICE_MODE", "true")

from ink_terminal import history as ink
from ink_terminal.chain import C
from lp_terminal.adapters.evm.keccak import keccak256
from lp_terminal.core import closed_history as ch, journal

ME, OTHER, TKN = "0x" + "aa" * 20, "0x" + "bb" * 20, "0x" + "cc" * 20
POOL, HEAD, T0 = "0x" + "12" * 32, 2000, 1_798_000_000
w = lambda n: f"{n % (1 << 256):064x}"
pad = lambda a: "0x" + a[2:].rjust(64, "0")
sent = lambda token, a, b, n: {"address": token, "topics": [ink.TRANSFER, pad(a), pad(b)], "data": "0x" + w(int(n))}
lp = lambda i, liq: {"address": C["v4PoolManager"], "topics": [ink.MODIFY, POOL, pad(C["v4PositionManager"])], "data": "0x" + w(150) + w(300) + w(liq) + w(i)}
usd = lambda v: v * 10 ** 6


def story(token_price_tick=0):
    U, PM, t = C["usdcToken"], C["v4PoolManager"], 10 ** 18
    rows = [
        (500, ME, [sent(U, ME, PM, usd(1000)), lp(1, 777)]),
        (600, ME, [sent(U, PM, ME, usd(600)), sent(TKN, PM, ME, 420 * t), lp(1, -777)]),          # re-entry: close,
        (610, ME, [sent(TKN, ME, PM, 420 * t), sent(U, PM, ME, usd(450))]),                       # sell,
        (620, ME, [sent(U, ME, PM, usd(1050)), lp(2, 888)]),                                      # and open again
        (620, OTHER, [sent(U, OTHER, ME, usd(5000))]),                                            # money sent in is not profit
        (700, ME, [sent(U, PM, ME, usd(1050)), lp(2, -888)]),                                     # closed without a move
        (800, ME, [sent(U, ME, PM, usd(300)), lp(3, 5)]),                                         # still open
    ]
    return [{"b": b, "from": f, "logs": logs, "h": f"0x{i + 1:064x}"} for i, (b, f, logs) in enumerate(rows)]


class Node:
    """A tiny Ink: answers batches from a list of transactions."""

    def __init__(self, past):
        self.past, self.seen, self.down = past, [], False

    def __call__(self, url, body=None, timeout=0, **_):
        assert isinstance(body, list)
        if self.down or "gel" in url and len(body) > 100 or "qnd" in url and len(body) > 15:
            return {"message": "rate limit"}
        return [{"id": q["id"], "result": self.one(q["method"], q["params"])} for q in reversed(body)]

    def one(self, m, a):
        self.seen.append(m)
        upto = lambda b: [t for t in self.past if t["b"] <= int(b, 16)]
        if m == "eth_blockNumber":
            return hex(HEAD)
        if m == "eth_getTransactionCount":
            return hex(sum(t["from"] == ME for t in upto(a[1])))
        if m == "eth_getBalance":
            return hex(10 ** 18 - 2_000_000 * sum(t["from"] == ME for t in upto(a[1])))
        if m == "eth_getTransactionReceipt":
            t = next(t for t in self.past if t["h"] == a[0])
            return {"from": t["from"], "status": "0x1", "transactionHash": t["h"], "gasUsed": hex(100_000), "effectiveGasPrice": hex(10), "l1Fee": hex(10 ** 6), "logs": t["logs"]}
        if m == "eth_getLogs":
            q = a[0]
            return [{**log, "transactionHash": t["h"]} for t in self.past if t["b"] == int(q["fromBlock"], 16) for log in t["logs"]
                    if all(x is None or x == y for x, y in zip(q["topics"], log["topics"]))]
        assert m == "eth_call", m                                    # reads only
        d, to = a[0]["data"], a[0]["to"]
        if d.startswith("0x86b6be7d"):
            assert d[10:60] == POOL[2:52]
            return "0x" + w(int(C["usdcToken"], 16)) + w(int(TKN, 16)) + w(500) + w(10) + w(0)
        if d == "0x0f28c97d":
            return "0x" + w(T0 + int(a[1], 16))
        if d == "0x313ce567":
            return "0x" + w(18)
        if d == "0x95d89b41":
            return "0x" + w(32) + w(3) + b"TKN".hex().ljust(64, "0")
        if d.startswith(("0xc815641c", "0x3850c7bd")):
            eth = to in ink.ETH_POOLS or ink.ETH_POOLS[1][2:] in d
            return "0x" + w(1) + w(202500 if eth else 276324)         # ETH near $1,600; the token near $1
        raise AssertionError(d)


class InkHistory(unittest.TestCase):
    def read(self, node, book=None):
        with mock.patch.object(ink, "http_json", node), mock.patch.object(ink, "pause", lambda s: None):
            return ink.sync(ME, book, lambda b: None)

    def test_signatures(self):
        h = lambda s: "0x" + keccak256(s.encode()).hex()
        self.assertEqual([ink.TRANSFER, ink.MODIFY, ink.INCREASE, ink.DECREASE],
                         [h("Transfer(address,address,uint256)"), h("ModifyLiquidity(bytes32,address,int24,int24,int256,bytes32)"),
                          h("IncreaseLiquidity(uint256,uint128,uint256,uint256)"), h("DecreaseLiquidity(uint256,uint128,uint256,uint256)")])
        sel = {"0x1698ee82": "getPool(address,address,uint24)", "0x28af8d0b": "getPool(address,address,int24)", "0x99fbab88": "positions(uint256)",
               "0x86b6be7d": "poolKeys(bytes25)", "0x0f28c97d": "getCurrentBlockTimestamp()", "0x95d89b41": "symbol()", "0xc815641c": "getSlot0(bytes32)"}
        for got, name in sel.items():
            self.assertEqual(got, h(name)[:10], name)

    def test_every_reentry_is_a_trade_and_deposits_are_not_profit(self):
        node = Node(story())
        p = self.read(node)
        rows = ink.closed_rows(p)
        self.assertEqual([r["symbol"] for r in rows], ["TKN", "TKN"])
        self.assertAlmostEqual(rows[0]["pnlUsd"], 50, places=2)
        self.assertAlmostEqual(rows[1]["pnlUsd"], 0, places=2)
        self.assertEqual(rows[0]["ts"], T0 + 610)
        self.assertAlmostEqual(rows[0]["pnlPct"], 5, places=2)
        self.assertEqual((p["nonce"], p["skipped"], len(ink.trades(p))), (6, 0, 3))
        node.seen.clear()
        self.read(node, json.loads(json.dumps(p)))                    # nothing new: nothing is read twice
        self.assertEqual(set(node.seen), {"eth_blockNumber", "eth_getTransactionCount"})

    def test_a_stop_half_way_goes_on_later(self):
        whole = story()
        part = self.read(Node([t for t in whole if t["b"] <= 600]))
        self.assertEqual(ink.closed_rows(part), [])                 # closed, but the token is not sold yet
        part["block"], part["nonce"] = 600, 2
        self.assertEqual(ink.closed_rows(self.read(Node(whole), part)), ink.closed_rows(self.read(Node(whole))))

    def test_a_dead_node_raises(self):
        node = Node(story())
        node.down = True
        with self.assertRaises(RuntimeError):
            self.read(node)


class Sources(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.dir = Path(tmp.name)
        ch._state.clear()

    def test_ink_from_the_chain_replaces_the_journal_once_it_is_complete(self):
        journal.record(self.dir, {"ts": T0, "chain": "ink", "symbol": "TKN", "pnlUsd": -1, "pnlPct": -1})
        node = Node(story())
        node.down = True
        with mock.patch.object(ink, "http_json", node), mock.patch.object(ink, "pause", lambda s: None):
            ch.refresh(self.dir, "ink", ME, wait=True)
            rows, src = ch.rows(self.dir, {"ink": ME})
            self.assertEqual((len(rows), src[0]["kind"]), (1, "journal"))
            self.assertIn("rate limit", src[0]["error"])
            node.down = False
            ch._state.clear()
            ch.refresh(self.dir, "ink", ME, wait=True)
        rows, src = ch.rows(self.dir, {"ink": ME})
        self.assertEqual((len(rows), src[0]["kind"], src[0]["error"]), (2, "chain", None))
        got = journal.review(rows)
        self.assertEqual((got["n"], got["wins"], got["even"], got["winRatePct"]), (2, 1, 1, 100.0))
        self.assertEqual((got["expectancy"]["wins"], got["expectancy"]["losses"]), (1, 0))
        self.assertEqual(ch.rows(self.dir, {"ink": OTHER})[1][0]["kind"], "journal")      # another wallet has its own file

    def test_solana_slices_closed_together_are_one_trade(self):
        pos = lambda closed, dep, pnl: {"createdAt": 1000, "closedAt": closed, "pnlUsd": str(pnl), "allTimeDeposits": {"total": {"usd": str(dep)}}}
        pools = [{"poolAddress": "P1", "tokenX": "AAA", "tokenY": "SOL", "lastClosedAt": 9000}, {"poolAddress": "P2", "tokenX": "B", "tokenY": "SOL", "lastClosedAt": 0}]
        asked = []
        closed = lambda *a: asked.append(a) or [pos(5000, 100, 5), pos(5030, 100, -1), pos(9000, 200, -20), pos(9001, 0, 0)]
        with mock.patch("dlmm_terminal.api.portfolio", lambda *_: pools), mock.patch("dlmm_terminal.api.position_pnl", closed):
            for _ in range(2):
                ch._state.clear()
                ch.refresh(self.dir, "solana", "SoLWallet", wait=True)
        rows, src = ch.rows(self.dir, {"solana": "SoLWallet"})
        self.assertEqual([(r["symbol"], r["pnlUsd"], r["pnlPct"]) for r in rows], [("AAA", 4.0, 2.0), ("AAA", -20.0, -10.0)])
        self.assertEqual((src[0]["kind"], len(asked)), ("chain", 1))          # a pool without a new close is not asked again

    def test_other_chains_use_the_net_journal_and_keep_what_it_does_not_know(self):
        now = time.time()
        for ts, pool, pnl in ((now - 90000, "0xold", 3), (now - 100, "0xp", 7), (now - 50, "0xq", 9)):
            journal.record(self.dir, {"ts": ts, "chain": "rh", "symbol": pool, "pool": pool, "depositUsd": 100, "pnlUsd": pnl, "pnlPct": pnl})
        j = {"chain": "rh", "symbol": "P", "pool": "0xP", "closedAt": now - 101, "openedAt": now - 7300, "inUsd": 100.0, "netUsd": -4.0, "waiting": 0, "auto": False}
        with mock.patch.object(ch.cashbook, "journeys", lambda d: [j, {**j, "pool": "0xq", "closedAt": now - 50, "waiting": 1}, {**j, "closedAt": None}]):
            rows, src = ch.rows(self.dir, {"rh": ME})
        self.assertEqual([(r["pool"], r["pnlUsd"]) for r in rows], [("0xold", 3), ("0xP", -4.0), ("0xq", 9)])
        self.assertEqual(src[0]["kind"], "journal")

    def test_losing_twice_is_not_called_a_high_win_rate(self):
        got = journal.review([{"chain": "ink", "symbol": s, "pnlUsd": u, "pnlPct": p} for s, u, p in (("A", -1.57, -0.13), ("B", -12.34, -1.22))])["expectancy"]
        self.assertFalse(got["investorATrap"])
        self.assertEqual(got["verdict"], "NEGATIVE EXPECTANCY")


if __name__ == "__main__":
    unittest.main()

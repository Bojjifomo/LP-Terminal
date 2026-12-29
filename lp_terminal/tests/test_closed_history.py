"""📊 Review: closed positions from the chain (Ink, Elysium, Robinhood), Meteora (Solana) and the net journal. Offline."""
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

from lp_terminal.adapters.evm.keccak import keccak256
from lp_terminal.core import chains, closed_history as ch, evm_history as evm, journal

ME, OTHER, TKN = "0x" + "aa" * 20, "0x" + "bb" * 20, "0x" + "cc" * 20
NO_RPC = {chains.CHAINS[c]["envRpc"]: "" for c in evm.CHAINS}
POOL, HEAD, T0 = "0x" + "12" * 32, 2000, 1_798_000_000
w = lambda n: f"{n % (1 << 256):064x}"
pad = lambda a: "0x" + a[2:].rjust(64, "0")
sent = lambda token, a, b, n: {"address": token, "topics": [evm.TRANSFER, pad(a), pad(b)], "data": "0x" + w(int(n))}
dollar = lambda c: list(c.stables)[-1]
usd = lambda v: v * 10 ** 6


def story(chain="ink"):
    c = evm.CHAINS[chain]
    U, PM, t = dollar(c), c.pm, 10 ** 18
    lp = lambda i, liq: {"address": PM, "topics": [evm.MODIFY, POOL, pad(c.npm4)], "data": "0x" + w(150) + w(300) + w(liq) + w(i)}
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
    """A tiny chain: answers batches from a list of transactions."""

    def __init__(self, past, chain="ink"):
        self.past, self.seen, self.down, self.c, self.urls = past, [], False, evm.CHAINS[chain], []
        self.size = {url: size for url, size, _ in reversed(self.c.nodes)}

    def __call__(self, url, body=None, timeout=0, **_):
        assert isinstance(body, list)
        self.urls.append(url)
        if self.down or len(body) > self.size.get(url, 0):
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
            return [{**log, "transactionHash": t["h"], "blockNumber": hex(t["b"])} for t in self.past if int(q["fromBlock"], 16) <= t["b"] <= int(q["toBlock"], 16) for log in t["logs"]
                    if all(x is None or x == y for x, y in zip(q["topics"], log["topics"]))]
        assert m == "eth_call", m                                    # reads only
        d, to = a[0]["data"], a[0]["to"]
        if d.startswith("0xbce38bd7"):                               # Multicall3: answer each call inside
            raw, parts = bytes.fromhex(d[10:]), []
            num = lambda at: int.from_bytes(raw[at:at + 32], "big")
            for i in range(num(64)):
                at = 96 + num(96 + 32 * i)
                size = num(at + 64)
                parts.append(self.one(m, [{"to": "0x" + raw[at + 12:at + 32].hex(), "data": "0x" + raw[at + 96:at + 96 + size].hex()}, a[1]])[2:])
            heads, tail = "", ""
            for x in parts:
                heads += w(32 * len(parts) + len(tail) // 2)
                tail += w(1) + w(64) + w(len(x) // 2) + x
            return "0x" + w(32) + w(len(parts)) + heads + tail
        if d.startswith("0x86b6be7d"):
            assert d[10:60] == POOL[2:52]
            return "0x" + w(int(dollar(self.c), 16)) + w(int(TKN, 16)) + w(500) + w(10) + w(0)
        if d == "0x0f28c97d":
            return "0x" + w(T0 + int(a[1], 16))
        if d == "0x313ce567":
            return "0x" + w(18)
        if d == "0x95d89b41":
            return "0x" + w(32) + w(3) + b"TKN".hex().ljust(64, "0")
        if d.startswith(("0xc815641c", "0x3850c7bd")):
            eth = any(x in (to, "0x" + d[10:]) for x in self.c.price_pools)
            return "0x" + w(1) + w(202500 if eth else 276324)         # ETH near $1,600; the token near $1
        raise AssertionError(d)


class History(unittest.TestCase):
    def read(self, node, book=None, env=None):
        with mock.patch.multiple(evm, http_json=node, pause=lambda s: None), mock.patch.dict(os.environ, {**NO_RPC, **(env or {})}):
            return evm.sync(node.c.id, ME, book, lambda b: None)

    def test_signatures(self):
        h = lambda s: "0x" + keccak256(s.encode()).hex()
        self.assertEqual([evm.TRANSFER, evm.MODIFY, evm.INCREASE, evm.DECREASE],
                         [h("Transfer(address,address,uint256)"), h("ModifyLiquidity(bytes32,address,int24,int24,int256,bytes32)"),
                          h("IncreaseLiquidity(uint256,uint128,uint256,uint256)"), h("DecreaseLiquidity(uint256,uint128,uint256,uint256)")])
        sel = {"0x1698ee82": "getPool(address,address,uint24)", "0x28af8d0b": "getPool(address,address,int24)", "0x99fbab88": "positions(uint256)",
               "0x86b6be7d": "poolKeys(bytes25)", "0x0f28c97d": "getCurrentBlockTimestamp()", "0x95d89b41": "symbol()", "0xc815641c": "getSlot0(bytes32)"}
        for got, name in sel.items():
            self.assertEqual(got, h(name)[:10], name)

    def test_every_reentry_is_a_trade_and_deposits_are_not_profit(self):
        node = Node(story())
        p = self.read(node)
        rows = evm.closed_rows("ink", p)
        self.assertEqual([r["symbol"] for r in rows], ["TKN", "TKN"])
        self.assertAlmostEqual(rows[0]["pnlUsd"], 50, places=2)
        self.assertAlmostEqual(rows[1]["pnlUsd"], 0, places=2)
        self.assertEqual(rows[0]["ts"], T0 + 610)
        self.assertAlmostEqual(rows[0]["pnlPct"], 5, places=2)
        self.assertEqual((p["nonce"], p["skipped"], len(evm.trades(p))), (6, 0, 3))
        node.seen.clear()
        self.read(node, json.loads(json.dumps(p)))                    # nothing new: nothing is read twice
        self.assertEqual(set(node.seen), {"eth_blockNumber", "eth_getTransactionCount"})

    def test_a_stop_half_way_goes_on_later(self):
        whole = story()
        part = self.read(Node([t for t in whole if t["b"] <= 600]))
        self.assertEqual(evm.closed_rows("ink", part), [])                 # closed, but the token is not sold yet
        part["block"], part["nonce"] = 600, 2
        self.assertEqual(evm.closed_rows("ink", self.read(Node(whole), part)), evm.closed_rows("ink", self.read(Node(whole))))

    def test_same_result_on_every_chain(self):
        want = [(x["symbol"], x["pnlPct"]) for x in evm.closed_rows("ink", self.read(Node(story())))]
        for chain in ("elysium", "rh"):
            node = Node(story(chain), chain)
            rows = evm.closed_rows(chain, self.read(node))
            self.assertEqual([(x["symbol"], x["pnlPct"]) for x in rows], want)
            self.assertEqual({x["chain"] for x in rows}, {chain})
            if node.c.wide_logs:
                self.assertEqual(node.seen.count("eth_getLogs"), 2)   # one question for the whole chain

    def test_own_rpc_first_and_dropped_when_it_cannot(self):
        own = {chains.CHAINS["rh"]["envRpc"]: "https://own.example/KEY"}
        self.addCleanup(evm._poor.clear)
        node = Node(story("rh"), "rh")
        node.size["https://own.example/KEY"] = 100
        self.read(node, env=own)
        self.assertEqual(set(node.urls), {"https://own.example/KEY"})
        node = Node(story("rh"), "rh")                                # its batches are refused: asked once, then the public one
        p = self.read(node, env=own)
        self.assertEqual((node.urls.count("https://own.example/KEY"), len(evm.closed_rows("rh", p))), (1, 2))
        node.down = True
        with self.assertRaises(RuntimeError) as e:
            self.read(node, env=own)
        self.assertNotIn("KEY", str(e.exception))

    def test_native_price_needs_two_pools_that_agree(self):
        c, slot = evm.CHAINS["rh"], lambda t: "0x" + w(1) + w(t)
        self.assertAlmostEqual(evm._native(c, [slot(202500), slot(-202500)]), 1e12 / 1.0001 ** 202500, places=3)
        self.assertIsNone(evm._native(c, [slot(202500), slot(210000)]))
        self.assertIsNone(evm._native(c, [slot(202500), None]))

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
        with mock.patch.multiple(evm, http_json=node, pause=lambda s: None), mock.patch.dict(os.environ, NO_RPC):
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
        with mock.patch("lp_terminal.adapters.solana.api.portfolio", lambda *_: pools), mock.patch("lp_terminal.adapters.solana.api.position_pnl", closed):
            for _ in range(2):
                ch._state.clear()
                ch.refresh(self.dir, "solana", "SoLWallet", wait=True)
        rows, src = ch.rows(self.dir, {"solana": "SoLWallet"})
        self.assertEqual([(r["symbol"], r["pnlUsd"], r["pnlPct"]) for r in rows], [("AAA", 4.0, 2.0), ("AAA", -20.0, -10.0)])
        self.assertEqual((src[0]["kind"], len(asked)), ("chain", 1))          # a pool without a new close is not asked again

    def test_other_chains_use_the_net_journal_and_keep_what_it_does_not_know(self):
        now = time.time()
        for ts, pool, pnl in ((now - 90000, "0xold", 3), (now - 100, "0xp", 7), (now - 50, "0xq", 9)):
            journal.record(self.dir, {"ts": ts, "chain": "bnb", "symbol": pool, "pool": pool, "depositUsd": 100, "pnlUsd": pnl, "pnlPct": pnl})
        j = {"chain": "bnb", "symbol": "P", "pool": "0xP", "closedAt": now - 101, "openedAt": now - 7300, "inUsd": 100.0, "netUsd": -4.0, "waiting": 0, "auto": False}
        with mock.patch.object(ch.cashbook, "journeys", lambda d: [j, {**j, "pool": "0xq", "closedAt": now - 50, "waiting": 1}, {**j, "closedAt": None}]):
            rows, src = ch.rows(self.dir, {"bnb": ME})
        self.assertEqual([(r["pool"], r["pnlUsd"]) for r in rows], [("0xold", 3), ("0xP", -4.0), ("0xq", 9)])
        self.assertEqual(src[0]["kind"], "journal")

    def test_losing_twice_is_not_called_a_high_win_rate(self):
        got = journal.review([{"chain": "ink", "symbol": s, "pnlUsd": u, "pnlPct": p} for s, u, p in (("A", -1.57, -0.13), ("B", -12.34, -1.22))])["expectancy"]
        self.assertFalse(got["investorATrap"])
        self.assertEqual(got["verdict"], "NEGATIVE EXPECTANCY")


if __name__ == "__main__":
    unittest.main()

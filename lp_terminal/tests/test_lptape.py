"""Offline unit & HTTP contract tests for 4-chain LP Tape & Smart Wallet Finder."""
from __future__ import annotations

import io
import json
import sqlite3
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import patch

from lp_terminal import web
from lp_terminal.core import auto, lptape


def _create_external_wallets_db(path: Path, with_pos_key: bool) -> None:
    """Create a realistic rh-wallet-finder (no pos_key) or elysium-wallet-finder (with pos_key) SQLite DB."""
    now = int(time.time())
    conn = sqlite3.connect(str(path))
    if with_pos_key:
        conn.executescript(
            """
            CREATE TABLE events (
              block INTEGER, log_index INTEGER, tx TEXT, ts INTEGER,
              token_id INTEGER, pool TEXT, tl INTEGER, tu INTEGER, delta TEXT,
              v_state INTEGER DEFAULT 0, a0 REAL, a1 REAL, f0 REAL, f1 REAL, u0 REAL, u1 REAL,
              pos_key TEXT, PRIMARY KEY (block, log_index)
            );
            CREATE TABLE positions (
              token_id INTEGER, owner TEXT, pool TEXT, tl INTEGER, tu INTEGER,
              valued INTEGER DEFAULT 1, dep_usd REAL, wd_usd REAL, fee_usd REAL, pnl_usd REAL,
              launch INTEGER DEFAULT 0, pos_key TEXT PRIMARY KEY
            );
            """
        )
    else:
        conn.executescript(
            """
            CREATE TABLE events (
              block INTEGER, log_index INTEGER, tx TEXT, ts INTEGER,
              token_id INTEGER, pool TEXT, tl INTEGER, tu INTEGER, delta TEXT,
              v_state INTEGER DEFAULT 0, a0 REAL, a1 REAL, f0 REAL, f1 REAL, u0 REAL, u1 REAL,
              PRIMARY KEY (block, log_index)
            );
            CREATE TABLE positions (
              token_id INTEGER PRIMARY KEY, owner TEXT, pool TEXT, tl INTEGER, tu INTEGER,
              valued INTEGER DEFAULT 1, dep_usd REAL, wd_usd REAL, fee_usd REAL, pnl_usd REAL,
              launch INTEGER DEFAULT 0
            );
            """
        )
    conn.executescript(
        """
        CREATE TABLE pools (id TEXT PRIMARY KEY, c0 TEXT, c1 TEXT, fee INTEGER, spacing INTEGER, hooks TEXT);
        CREATE TABLE wallets (
          addr TEXT PRIMARY KEY, first_seen INTEGER, last_seen INTEGER,
          n_pos INTEGER, n_open INTEGER, n_closed INTEGER, score REAL
        );
        CREATE TABLE labels (addr TEXT PRIMARY KEY, label TEXT, notes TEXT, starred INTEGER DEFAULT 0, ref TEXT);
        """
    )
    pool = "0x" + "aa" * 32
    whale = "0x1111111111111111111111111111111111111111"
    conn.execute("INSERT INTO pools VALUES (?, ?, ?, 3000, 60, '')", (pool, "0xusdg", "0xtok"))
    conn.execute("INSERT INTO wallets VALUES (?, ?, ?, 14, 2, 12, 86.5)", (whale, now - 86400, now - 60, ))
    conn.execute("INSERT INTO labels VALUES (?, 'Alpha Whale', 'top lp', 1, 'multiday')", (whale,))
    if with_pos_key:
        conn.execute(
            "INSERT INTO positions VALUES (101, ?, ?, -1000, 0, 1, 5000, 5600, 320, 600, 0, 'v4:101')",
            (whale, pool),
        )
        conn.execute(
            "INSERT INTO events VALUES (500, 1, '0xtxadd1', ?, 101, ?, -1000, 0, '500000000', 1, 2500.0, 0.0, 0, 0, 1.0, 2.0, 'v4:101')",
            (now - 300, pool),
        )
        conn.execute(
            "INSERT INTO events VALUES (505, 2, '0xtxrem1', ?, 101, ?, -1000, 0, '-200000000', 1, 1000.0, 0.0, 0, 0, 1.0, 2.0, 'v4:101')",
            (now - 120, pool),
        )
    else:
        conn.execute(
            "INSERT INTO positions VALUES (101, ?, ?, -1000, 0, 1, 5000, 5600, 320, 600, 0)",
            (whale, pool),
        )
        conn.execute(
            "INSERT INTO events VALUES (500, 1, '0xtxadd1', ?, 101, ?, -1000, 0, '500000000', 1, 2500.0, 0.0, 0, 0, 1.0, 2.0)",
            (now - 300, pool),
        )
        conn.execute(
            "INSERT INTO events VALUES (505, 2, '0xtxrem1', ?, 101, ?, -1000, 0, '-200000000', 1, 1000.0, 0.0, 0, 0, 1.0, 2.0)",
            (now - 120, pool),
        )
    conn.commit()
    conn.close()


class TestLpTapeAndWalletFinder(unittest.TestCase):
    def setUp(self):
        lptape._TAPE_CACHE.clear()

    def test_rh_and_elysium_route_readonly_to_external_wallets_db(self):
        pool = "0x" + "aa" * 32
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            rh_db = root / "rh_wallets.db"
            ely_db = root / "ely_wallets.db"
            _create_external_wallets_db(rh_db, with_pos_key=False)
            _create_external_wallets_db(ely_db, with_pos_key=True)

            with patch.dict("os.environ", {"RH_WALLET_DB": str(rh_db), "ELYSIUM_WALLET_DB": str(ely_db), "LP_OFFLINE": "1"}):
                for cid, repo in (("rh", "rh-wallet-finder"), ("elysium", "elysium-wallet-finder")):
                    tape = lptape.get_lp_tape(root, cid, pool, hours=6.0)
                    self.assertTrue(tape["ok"])
                    self.assertIn(repo, tape["source"])
                    self.assertEqual(len(tape["rows"]), 2)
                    self.assertEqual(tape["addUsd"], 2500.0)
                    self.assertEqual(tape["removeUsd"], 1000.0)
                    self.assertEqual(tape["smartCount"], 1)
                    sm = tape["rows"][0]["smart"]
                    self.assertEqual(sm["grade"], "S")
                    self.assertEqual(sm["label"], "Alpha Whale")
                    self.assertTrue(sm["starred"])
                    self.assertEqual(sm["pnlUsd"], 600.0)

                    wf = lptape.get_smart_wallets(root, cid, limit=10)
                    self.assertTrue(wf["ok"])
                    self.assertTrue(wf["routed"])
                    self.assertTrue(wf["connected"])
                    self.assertEqual(wf["totalWallets"], 1)
                    self.assertEqual(wf["rows"][0]["grade"], "S")
                    self.assertEqual(wf["rows"][0]["winRate"], 100.0)

    def test_solana_dlmm_tx_parsing_and_builtin_wallet_finder(self):
        pool = "PoolSolana111111111111111111111111111111111"
        wallet = "4rEqgVGx2g5S2vENAvqLCUPp2sGihdfW9ZDnShkbbtcQ"
        mint = "TokenMint1111111111111111111111111111111111"
        tx_add = {
            "slot": 483882657,
            "blockTime": int(time.time()) - 120,
            "transaction": {
                "signatures": ["SigAdd1111111111111111111111111111111111111111"],
                "message": {"accountKeys": [{"pubkey": wallet, "signer": True}]},
            },
            "meta": {
                "err": None,
                "fee": 5000,
                "preBalances": [10_000_000_000],
                "postBalances": [5_999_995_000],
                "preTokenBalances": [{"owner": wallet, "mint": mint, "uiTokenAmount": {"uiAmount": 1000.0}}],
                "postTokenBalances": [{"owner": wallet, "mint": mint, "uiTokenAmount": {"uiAmount": 1000.0}}],
                "logMessages": [
                    f"Program {lptape.METEORA_DLMM_PROGRAM} invoke [1]",
                    "Program log: Instruction: AddLiquidityByStrategy",
                    f"Program {lptape.METEORA_DLMM_PROGRAM} success",
                ],
            },
        }
        parsed = lptape.parse_solana_dlmm_tx(tx_add, pool, mint, price_usd=0.5, sol_usd=150.0, me=None)
        self.assertIsNotNone(parsed)
        self.assertEqual(parsed["kind"], "add")
        self.assertEqual(parsed["wallet"], wallet)
        self.assertAlmostEqual(parsed["usd"], 600.0, delta=0.5)

        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            n = lptape.record_local_events(root, "solana", pool, "INSTAR", [parsed])
            self.assertEqual(n, 1)
            lbl = lptape.label_local_wallet(root, "solana", wallet, label="Sol Whale", starred=True)
            self.assertTrue(lbl["ok"])
            wf = lptape.get_smart_wallets(root, "solana")
            self.assertTrue(wf["ok"])
            self.assertTrue(wf["builtin"])
            self.assertEqual(wf["totalWallets"], 1)
            self.assertEqual(wf["rows"][0]["wallet"], wallet)
            self.assertEqual(wf["rows"][0]["label"], "Sol Whale")
            self.assertTrue(wf["rows"][0]["starred"])
            self.assertGreater(wf["rows"][0]["score"], 20.0)

    def test_bnb_v3_v4_log_decode_and_builtin_wallet_finder(self):
        # V3 Mint log: topics[0]=T_MINT, topics[2]=tickLower(-600), topics[3]=tickUpper(0)
        lo_hex = "0x" + format((-600) & ((1 << 256) - 1), "064x")
        hi_hex = "0x" + format(0, "064x")
        data_hex = "0x" + "0" * 64 + format(500000, "064x") + format(10**18, "064x") + format(2 * 10**18, "064x")
        lg = {
            "topics": [lptape.T_MINT, "0x" + "0" * 64, lo_hex, hi_hex],
            "data": data_hex,
            "transactionHash": "0x" + "cd" * 32,
            "blockNumber": hex(45000000),
            "logIndex": "0x1",
        }
        dec = lptape.decode_evm_lp_log(lg, is_v4=False)
        self.assertIsNotNone(dec)
        self.assertEqual(dec["kind"], "add")
        self.assertEqual(dec["tickLower"], -600)
        self.assertEqual(dec["tickUpper"], 0)
        self.assertEqual(dec["amount0"], 10**18)

        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            w = "0x2222222222222222222222222222222222222222"
            lptape.record_local_events(root, "bnb", "0xpoolbnb", "CAKE", [
                {"kind": "add", "wallet": w, "usd": 1200.0, "loPct": -10.0, "hiPct": 0.0, "tx": "0x1", "at": int(time.time()) - 60},
                {"kind": "remove", "wallet": w, "usd": 1280.0, "loPct": -10.0, "hiPct": 0.0, "tx": "0x2", "at": int(time.time()) - 10},
            ])
            wf = lptape.get_smart_wallets(root, "bnb")
            self.assertTrue(wf["ok"])
            self.assertEqual(wf["totalWallets"], 1)
            self.assertEqual(wf["rows"][0]["addUsd"], 1200.0)
            self.assertEqual(wf["rows"][0]["removeUsd"], 1280.0)
            self.assertEqual(wf["rows"][0]["avgWidthPct"], 10.0)

    def test_http_routes_all_four_chains(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            stores = {c: auto.Store(root / c) for c in web.chains.CHAIN_ORDER}
            with patch.object(web, "DATA", root), \
                 patch.object(web, "STORES", stores), \
                 patch.object(web, "init_runtime", lambda: None), \
                 patch.object(web, "practice_mode", lambda: True), \
                 patch.dict("os.environ", {"LP_OFFLINE": "1"}):

                def req(path, body=None):
                    resp_buf = []

                    class H(web.Handler):
                        def setup(s):
                            data = json.dumps(body).encode() if body is not None else b""
                            method = "POST" if body is not None else "GET"
                            s.rfile = io.BytesIO(
                                (f"{method} /api/{path} HTTP/1.0\r\nContent-Length: {len(data)}\r\n\r\n").encode() + data
                            )
                            s.wfile = io.BytesIO()

                        def finish(s):
                            resp_buf.append(s.wfile.getvalue())

                    H(None, ("127.0.0.1", 1), None)
                    hdr, raw = resp_buf[0].split(b"\r\n\r\n", 1)
                    return int(hdr.split()[1]), json.loads(raw)

                for ch in ("elysium", "rh", "solana", "bnb"):
                    code, tape = req(f"lptape?chain={ch}&pool=0xpool123&hours=6")
                    self.assertEqual(code, 200)
                    self.assertTrue(tape["ok"])
                    self.assertIn("rows", tape)

                    code2, wf = req(f"wallets?chain={ch}&limit=10")
                    self.assertEqual(code2, 200)
                    self.assertTrue(wf["ok"])
                    self.assertIn("rows", wf)

                code3, lbl = req("wallets/label?chain=solana", {"wallet": "SolWallet111", "label": "Top", "starred": True})
                self.assertEqual(code3, 200)
                self.assertTrue(lbl["ok"])

                code4, scan = req("wallets/scan?chain=bnb", {"pool": "0xpoolbnb", "hours": 2})
                self.assertEqual(code4, 200)
                self.assertTrue(scan["ok"])


if __name__ == "__main__":
    unittest.main()

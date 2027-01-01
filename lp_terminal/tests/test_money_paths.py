"""Money paths that went wrong quietly: who may trade, failed reads, guessed deposits, leftover sales. Offline, nothing is sent."""
import json
import os
import tempfile
import threading
import unittest
import urllib.error
import urllib.request
from http.server import ThreadingHTTPServer
from pathlib import Path
from unittest.mock import patch

from lp_terminal import engines, web
from lp_terminal.adapters.elysium import engine as ely
from lp_terminal.adapters.rh import chain as rh_chain, engine as r_eng, node as r_node
from lp_terminal.adapters.solana import engine as d_eng, node as d_node
from lp_terminal.cli import load_chain_config
from lp_terminal.core import auto

WALLET, TOKEN, POOL = "0x" + "cd" * 20, "0x" + "ab" * 20, "0x" + "ef" * 32


class Folder(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.dir = Path(tmp.name)
        self.on(patch.object(engines, "DATA", self.dir))

    def on(self, p):
        self.addCleanup(p.stop)
        return p.start()


class Access(unittest.TestCase):
    """POST routes that trade or change a rule."""
    PATHS = ("/api/trade/close", "/api/auto/set", "/api/auto/global", "/api/settings", "/api/settings/reset", "/api/limits", "/api/pool-alerts")

    def post(self, path, headers, body=None, local=True, pin=""):
        srv = ThreadingHTTPServer(("127.0.0.1", 0), web.Handler)
        threading.Thread(target=srv.serve_forever, daemon=True).start()
        try:
            with patch.object(web, "run_trade_action", return_value={"ok": True}) as run, patch.object(web.Handler, "_is_local", return_value=local), \
                    patch.dict(os.environ, {"LP_WEB_PIN": pin}):
                self.run = run
                req = urllib.request.Request(f"http://127.0.0.1:{srv.server_port}{path}?chain=solana", json.dumps(body or {"id": "x"}).encode(),
                                             {"Content-Type": "application/json", **headers})
                try:
                    with urllib.request.urlopen(req, timeout=10) as r:
                        return r.status, json.load(r)
                except urllib.error.HTTPError as e:
                    return e.code, json.load(e)
        finally:
            srv.shutdown()
            srv.server_close()

    def test_another_website_or_a_bare_request_is_refused(self):
        for path in self.PATHS:
            for headers in ({}, {"X-LP-Trade": "1", "Origin": "https://evil.example"}):
                self.assertEqual(self.post(path, headers)[0], 403, (path, headers))
                self.assertFalse(self.run.called)
        self.assertEqual(self.post("/api/prefs", {"Origin": "https://evil.example"})[0], 403)

    def test_the_page_on_this_computer_needs_no_pin(self):
        code, res = self.post("/api/trade/close", {"X-LP-Trade": "1"})
        self.assertEqual((code, res["ok"], self.run.called), (200, True, True))

    def test_a_phone_needs_the_pin_and_the_pin_goes_no_further(self):
        for pin, typed, code in (("", "", 403), ("2468", "", 403), ("2468", "1111", 403), ("2468", "2468", 200)):
            got, res = self.post("/api/trade/close", {"X-LP-Trade": "1"}, {"id": "x", "pin": typed}, local=False, pin=pin)
            self.assertEqual(got, code, (pin, typed))
            if code == 403:
                self.assertIn("PIN", res["error"])              # the page then asks for it again
        self.assertNotIn("2468", str(self.run.call_args))


class Bnb(Folder):
    def setUp(self):
        super().setUp()
        self.on(patch.object(engines, "_offline", return_value=False))
        self.on(patch.object(engines, "practice_mode", return_value=False))

    def read(self, res):
        with patch.object(engines, "_run_bnb_node", return_value=res):
            return engines.bnb_portfolio(WALLET, load_chain_config("bnb"))

    def test_a_failed_read_is_an_error_and_never_no_positions(self):
        with self.assertRaises(RuntimeError):
            self.read({"ok": False, "error": "RPC 429"})

    def test_a_partial_read_is_said_and_keeps_the_known_ids(self):
        full = {"ok": True, "owner": WALLET, "rows": [], "balances": {}}
        self.read({**full, "v4TokenIds": ["7", "8"], "partial": False})
        pf = self.read({**full, "v4TokenIds": ["7"], "partial": True})
        self.assertTrue(pf["partial"])
        self.assertEqual(sorted(map(str, engines._load_bnb_v4_ids(WALLET))), ["7", "8"])

    def trade(self, action, body, res):
        with patch.object(engines, "_run_bnb_node", return_value=res) as run, patch.object(engines, "load_env"), \
                patch.dict(os.environ, {"BNB_PRIVATE_KEY": "not-a-key"}):
            out = engines.execute_bnb(action, {"pool": POOL, **body}, WALLET, load_chain_config("bnb"))
        return out, run.call_args[0][0]

    def test_a_flip_keeps_the_deposit_it_started_with(self):
        engines._save_bnb_meta({"1": {"depositUsd": 600.0, "claimedUsd": 10.0}, "2": {"depositUsd": 400.0}})
        self.trade("flip", {"ids": ["1", "2"], "to": "ask"}, {"ok": True, "positions": ["3", "4"]})
        meta = engines._load_bnb_meta()
        self.assertEqual(sum(meta[i]["depositUsd"] for i in ("3", "4")), 1000)
        self.assertEqual(sum(meta[i]["claimedUsd"] for i in ("3", "4")), 10)

    def test_start_distance_is_below_the_price_whatever_the_sign(self):
        for top in (10, -10):
            _, args = self.trade("open", {"usd": 100, "top": top, "bottom": 60}, {"ok": True, "positions": []})
            self.assertEqual(args[args.index("--top") + 1], "-10.0")
        _, args = self.trade("open", {"usd": 100, "top": 0, "bottom": 60}, {"ok": True, "positions": []})
        self.assertEqual(args[args.index("--top") + 1], "0.0")


class RhRows(Folder):
    def setUp(self):
        super().setUp()
        engines._RH_MINT_SIDE.clear()
        engines._RH_MINT_FAILS.clear()
        self.on(patch.object(engines, "_offline", return_value=False))

    def row(self, **k):
        return {"rows": [{"pool": POOL, "state": "below", "heldHours": 0.2, "amountQuote": 0.0, "amountToken": 5.0, "valueUsd": 500.0, "feesUsd": 0.0,
                          "depositUsd": 1000.0, "pnlUsd": -500.0, "pnlPct": -50.0, "quoteSide": 1, "events": [],
                          "positions": [{"tokenId": 7, "tickLower": 100, "tickUpper": 200, "mintBlock": 50}], **k}], "balances": {}}

    def at_tick(self, tick):
        word = lambda v: f"{v % (1 << 256):064x}"
        return patch.object(rh_chain, "eth_call", return_value="0x" + word(1 << 96) + word(tick) + word(0) + word(0))

    def test_a_crash_is_a_loss_and_a_token_only_mint_is_a_flip(self):
        for tick, kind, dep, pnl in ((250, None, 1000.0, -500.0), (50, "ask", 500.0, 0.0)):
            engines._RH_MINT_SIDE.clear()
            (self.dir / "rh" / "flips.json").unlink(missing_ok=True)
            with self.at_tick(tick):
                r = engines.normalize_rh_portfolio(self.row())["rows"][0]
            self.assertEqual((r.get("kind") == "ask", r["depositUsd"], r["pnlUsd"]), (kind == "ask", dep, pnl))

    def test_nothing_known_means_nothing_rewritten(self):
        with patch.object(rh_chain, "eth_call", side_effect=rh_chain.RpcError("down")):
            r = engines.normalize_rh_portfolio(self.row())["rows"][0]
        self.assertEqual((r["depositUsd"], (self.dir / "rh" / "flips.json").exists()), (1000.0, False))

    def test_an_old_wrong_guess_is_taken_back_and_a_recorded_flip_is_not(self):
        engines._save_rh_flips({"7": {"kind": "ask", "depositUsd": 500.0, "t": 1}})
        with self.at_tick(250):
            self.assertEqual(engines.normalize_rh_portfolio(self.row())["rows"][0]["depositUsd"], 1000.0)
        self.assertEqual(engines._load_rh_flips(), {})
        engines.record_rh_flip(["7"], "ask", 800.0)
        with self.at_tick(250):
            self.assertEqual(engines.normalize_rh_portfolio(self.row())["rows"][0]["depositUsd"], 800.0)

    def test_claimed_fees_stay_in_the_pnl(self):
        engines.record_rh_claim(["7"], 40.0)
        r = engines.normalize_rh_portfolio(self.row(state="in", valueUsd=990.0, pnlUsd=-10.0))["rows"][0]
        self.assertEqual((r["claimedUsd"], r["pnlUsd"], r["pnlPct"]), (40.0, 30.0, 3.0))

    def test_claim_dollars_come_from_the_receipt(self):
        row = {"quote": rh_chain.USDG, "token": TOKEN, "tokenUsd": 2.0, "decimals": 18}
        self.assertEqual(engines._rh_claim_usd(row, {rh_chain.USDG: "3000000", TOKEN: str(10 ** 18)}, None), 5.0)
        self.assertIsNone(engines._rh_claim_usd({**row, "tokenUsd": None}, {TOKEN: "5"}, None))

    def test_reentry_keeps_the_shape_unless_a_range_is_given(self):
        for extra, same in (({}, True), ({"bottom": 40}, False)):
            with patch.object(engines, "ensure_rh", return_value=r_eng), patch.object(engines, "practice_mode", return_value=False), \
                    patch.object(engines, "_sync_practice_env"), patch.object(r_node, "trade_wallet", return_value={"ok": True, "address": WALLET}), \
                    patch.object(r_node, "run", return_value={"ok": True}) as run:
                engines.execute_rh("reenter", {"ids": ["1", "2"], "pool": POOL, **extra}, WALLET, load_chain_config("rh"))
            args = run.call_args[0][1]
            self.assertEqual(("--same" in args, "--slices" in args), (same, not same))


class Solana(Folder):
    def setUp(self):
        super().setUp()
        self.on(patch.dict(engines._SOL_USD_CACHE, clear=True))

    def test_no_price_is_no_guess(self):
        with patch.object(engines, "_last_sol_usd", return_value=None), patch.object(engines, "_offline", return_value=False), \
                patch("lp_terminal.adapters.base.http_json", side_effect=OSError("down")) as get:
            self.assertIsNone(engines._sol_usd_now())
            self.assertIsNone(engines._sol_usd_now())
            self.assertEqual(get.call_count, 1)                 # not asked again right away
        with patch.object(engines, "_last_sol_usd", return_value=180.0):
            self.assertEqual(engines._sol_usd_now(), 180.0)

    def test_an_order_in_dollars_waits_for_a_price_and_one_in_sol_does_not(self):
        with patch.object(engines, "ensure_solana", return_value=(d_eng, load_chain_config("solana"))), patch.object(engines, "practice_mode", return_value=False), \
                patch.object(engines, "_sync_solana_env"), patch.object(engines, "_sol_usd_now", return_value=None), \
                patch.object(d_node, "trade_wallet", return_value={"ok": True, "pubkey": WALLET}), patch.object(d_node, "run", return_value={"ok": True}) as run:
            cfg = load_chain_config("solana")
            res = engines.execute_solana("open", {"pool": "p", "usd": 1000}, WALLET, cfg)
            self.assertEqual((res["ok"], res["sent"], run.called), (False, False, False))
            engines.execute_solana("open", {"pool": "p", "usd": 1000, "sol": 5, "top": 10}, WALLET, cfg)
            args = run.call_args[0][1]
            self.assertEqual((args[args.index("--sol") + 1], args[args.index("--top") + 1]), ("5.0", "10.0"))


class Leftover(Folder):
    """Elysium: the position is closed and its token did not sell."""
    def setUp(self):
        super().setUp()
        self.files = {}
        self.on(patch.object(ely, "_jload", lambda n, d=None: json.loads(json.dumps(self.files.get(n, d)))))
        self.on(patch.object(ely, "_jsave", lambda n, d: self.files.__setitem__(n, json.loads(json.dumps(d)))))
        self.said = []
        self.on(patch.object(ely, "notify", self.said.append))

    def queue(self, **k):
        res = {"ok": False, "sent": True, "requiresAttention": True, "retrySale": True, "saleError": "thin",
               "leftover": {"pool": POOL, "token": TOKEN, "amount": "1000"}, **k}
        return ely.queue_leftover(res, {"symbol": "ABC", "id": "r1"})

    def left(self):
        return next(iter(self.files["leftovers.json"].values()))

    def test_only_a_sale_that_was_never_sent_is_queued(self):
        self.assertFalse(self.queue(retrySale=False))
        self.assertNotIn("leftovers.json", self.files)
        self.assertTrue(self.queue())

    def test_what_happens_next(self):
        for res, status, amount in (
                ({"ok": True, "sent": True, "hash": "0x1", "left": "0"}, "done", "1000"),
                ({"ok": False, "sent": True, "requiresAttention": True, "status": "partial", "hash": "0x1", "left": "400"}, "selling", "400"),
                ({"ok": False, "sent": False, "retryable": True, "error": "thin"}, "selling", "1000"),
                ({"ok": False, "sent": True, "requiresAttention": True, "status": "confirmation_unknown"}, "failed", "1000")):
            self.files.clear()
            self.queue()
            ely.retry_queued(lambda v: res)
            self.assertEqual((self.left()["status"], self.left()["amount"], self.left()["tries"]), (status, amount, 1))
            calls = []
            ely.retry_queued(lambda v: calls.append(v) or res)
            self.assertEqual(bool(calls), status == "selling")   # a result that is not certain is never followed by another sale

    def test_six_tries_and_a_busy_wallet_is_not_one(self):
        self.queue()
        ely.retry_queued(lambda v: {"ok": False, "sent": False, "locked": True})
        self.assertEqual(self.left()["tries"], 0)
        for _ in range(8):
            ely.retry_queued(lambda v: {"ok": False, "sent": False, "retryable": True, "error": "thin"})
        self.assertEqual((self.left()["status"], self.left()["tries"]), ("failed", ely.SELL_TRIES))

    def test_an_old_one_is_not_sold_by_surprise(self):
        self.queue()
        self.files["leftovers.json"][f"{POOL}|{TOKEN}"]["at"] -= 90000
        ely.retry_queued(lambda v: self.fail("sold"))
        self.assertEqual(self.left()["status"], "failed")

    def test_the_server_sells_it_as_a_guarded_swap_and_closes_the_rule(self):
        self.queue()
        store = auto.Store(self.dir)
        with store._lock:
            d = store._read()
            d["rules"]["r1"] = {"status": "attention", "msg": "x"}
            store._write(d)
        with patch.object(web, "practice_mode", return_value=False), patch.object(engines, "_offline", return_value=False), \
                patch.object(engines, "ensure_elysium", return_value=ely), patch.object(ely, "use"), patch.dict(web.STORES, {"elysium": store}), \
                patch.object(web, "run_trade_action", return_value={"ok": True, "sent": True}) as run:
            web._sell_leftovers(WALLET)
        chain, action, params = run.call_args[0]
        self.assertEqual((chain, action, params["_raw"], params["token"]), ("elysium", "swap", "1000", TOKEN))
        self.assertEqual(store.view()["rules"]["r1"]["status"], "done")


if __name__ == "__main__":
    unittest.main()

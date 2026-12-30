"""A stop loss closes, or says that it cannot. Offline: no node, no network, no wallet."""
import json
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import patch

from lp_terminal import web
from lp_terminal.core import auto, execution, notify, pending_open, preflight, rpc_switch
from lp_terminal.tests.test_arena_web import Base

ROW = {"id": "p1", "pool": "0xpool", "symbol": "TOK", "state": "in", "pnlPct": -25.0, "valueUsd": 100, "positions": [{"tokenId": "1"}]}
FAIL = {"ok": False, "sent": False, "retryable": True, "error": "quote gagal"}


class Stop(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.store, self.said, self.calls, self.phone = auto.Store(Path(tmp.name) / "ink"), [], [], []
        self.store.set_rule("p1", {"sl": 20}, ROW, 1000)
        p = patch.object(notify, "_enqueue", side_effect=lambda t: self.phone.append(t) or True)
        p.start()
        self.addCleanup(p.stop)

    def rule(self):
        return self.store.view()["rules"]["p1"]

    def tick(self, now, pnl=-25.0, answer=None, again=None, rows=None, partial=False):
        """again: the PnL of each following reading; an exception or None is a reading that failed."""
        left = list(again if again is not None else [pnl])

        def reread(row):
            got = left.pop(0) if left else pnl
            if isinstance(got, Exception):
                raise got
            return ({**row, "pnlPct": got} if got is not None else None), False

        def execute(action, rule, row, d):
            self.calls.append((action, d.get("attempt"), row["pnlPct"]))
            return dict(answer or {"ok": True})
        return auto.run_once(self.store, [{**ROW, "pnlPct": pnl}] if rows is None else rows, partial, now, execute, self.said.append, reread)

    def test_two_readings_close(self):
        self.tick(2000)
        self.assertEqual((self.calls, self.rule()["status"]), ([("exit", 0, -25.0)], "done"))
        self.assertNotIn("trouble", self.rule())

    def test_one_odd_price_does_not_close(self):
        self.tick(2000, pnl=-60, again=[-3])
        self.assertEqual((self.calls, self.rule()["status"], self.rule()["pnlPct"]), ([], "armed", -3))
        self.assertNotIn("trouble", self.rule())

    def test_readings_far_apart_need_a_third(self):
        self.tick(2000, pnl=-60, again=[-25, -4])
        self.assertEqual(self.calls, [])
        self.tick(2060, pnl=-60, again=[-25, -26])
        self.assertEqual(self.calls, [("exit", 0, -26)])

    def test_the_check_before_counts_when_a_second_reading_fails(self):
        self.tick(2000, again=[OSError()])
        self.assertEqual((self.calls, self.rule()["trouble"]["code"]), ([], "unconfirmed"))
        self.tick(2035, again=[None])
        self.assertEqual(len(self.calls), 1)

    def test_a_false_peak_does_not_set_the_trailing_stop(self):
        self.store.set_rule("p1", {"trailStart": 3, "trailDrop": 2}, ROW, 1000)
        self.tick(2000, pnl=1.0)
        self.tick(2060, pnl=40.0, again=[1.2])
        self.assertEqual(self.rule()["peakPnlPct"], 1.0)
        self.tick(2120, pnl=1.1)
        self.assertEqual((self.calls, self.rule()["status"]), ([], "armed"))
        self.tick(2180, pnl=40.0, again=[39.0])                 # a real jump counts
        self.assertEqual(self.rule()["peakPnlPct"], 40.0)

    def test_it_keeps_trying_after_three_failures_and_calls_the_phone(self):
        now = 2000
        for _ in range(40):
            self.tick(now, answer=FAIL)
            now += auto.RETRY_SEC
        rule = self.rule()
        self.assertEqual((rule["status"], rule["trouble"]["code"], rule["trouble"]["hit"]), ("armed", "failed", True))
        self.assertGreater(len(self.calls), 5)
        self.assertEqual([a for _, a, _ in self.calls[:4]], [0, 1, 2, 3])          # each try can use another RPC
        self.assertIn("KENA tapi belum nutup", self.phone[0])
        self.assertEqual(len(self.phone), 1)                                         # once per half hour
        self.assertEqual(sum("🎯" in t for t in self.said), 1)
        self.assertLess(auto.next_wait(self.store, 60), 60)
        self.tick(now + 400)
        self.assertEqual(self.rule()["status"], "done")
        self.assertEqual(auto.next_wait(self.store, 60), 60)

    def test_a_refused_check_is_not_a_quiet_loop(self):
        for i in range(4):
            self.tick(2000 + 40 * i, answer=preflight.rejected("rpc_degraded"))
        self.assertEqual((self.rule()["status"], self.rule()["trouble"]["code"], len(self.phone)), ("armed", "refused", 1))

    def test_an_unreadable_position_is_said(self):
        for kind, kw in (("price", {"pnl": None}), ("position", {"rows": [], "partial": True})):
            self.store.set_rule("p1", {"sl": 20}, ROW, 1000)
            self.phone.clear()
            for i in range(5):
                self.tick(2000 + 60 * i, **kw)
            self.assertEqual((self.rule()["trouble"]["code"], self.rule()["status"], len(self.phone)), (kind, "armed", 1))
            self.assertIn("nggak jaga", self.phone[0])
            self.said.clear()
            self.tick(2400, pnl=-5)
            self.assertNotIn("trouble", self.rule())
            self.assertIn("jaga lagi", self.said[0])

    def test_the_whole_check_failing_is_said(self):
        for i in range(5):
            auto.cannot_watch(self.store, "portfolio", 2000 + 60 * i)
        self.assertEqual((self.rule()["trouble"]["code"], len(self.phone)), ("portfolio", 1))

    def test_a_short_hiccup_stays_quiet(self):
        self.tick(2000, pnl=None)
        self.tick(2060, pnl=-5)
        self.assertEqual((self.phone, self.said), ([], []))

    def test_one_empty_answer_does_not_switch_it_off(self):
        self.tick(2000, rows=[])
        self.assertEqual(self.rule()["status"], "armed")
        self.tick(2060, pnl=-5)
        self.assertNotIn("goneAt", self.rule())
        self.tick(2120, rows=[])
        self.tick(2180, rows=[])
        self.assertEqual(self.rule()["status"], "done")

    def test_nothing_is_repeated_once_something_was_sent(self):
        self.tick(2000, answer={"ok": False, "sent": True, "status": "confirmation_unknown", "requiresAttention": True})
        self.tick(2100)
        self.assertEqual((len(self.calls), self.rule()["status"]), (1, "attention"))

    def test_a_revert_stops_and_says_close_by_hand(self):
        self.tick(2000, answer={"ok": False, "sent": True, "status": "reverted", "requiresAttention": False})
        self.assertEqual(self.rule()["status"], "failed")
        self.assertIn("Tutup manual sekarang", self.phone[0])

    def test_pause_wins(self):
        self.store.set_global({"paused": True})
        self.tick(2000)
        self.assertEqual(self.calls, [])

    def test_a_new_rule_forgets_the_trouble(self):
        self.tick(2000, answer=FAIL)
        self.store.set_rule("p1", {"sl": 30}, ROW, 2100)
        self.assertNotIn("trouble", self.rule())

    def test_ink_alerts_and_no_error_text_on_the_phone(self):
        self.assertTrue(notify.critical("ink", "p1", {"status": "partial", "requiresAttention": True, "operationId": "x1"}))
        notify.guard("ink", "TOK<script>https://x", "failed", 3, True, -21.5)
        self.assertNotIn("<", self.phone[-1])
        self.assertIn("-21.5%", self.phone[-1])


class Phone(unittest.TestCase):
    def test_ntfy_topics(self):
        for value, url in (("rahasia-panjang-123", "https://ntfy.sh/rahasia-panjang-123"), ("https://n.example.com/abc", "https://n.example.com/abc"),
                           ("http://x.com/abc", ""), ("ada spasi", ""), ("", "")):
            with patch.dict("os.environ", {"NTFY_TOPIC": value, "TELEGRAM_BOT_TOKEN": ""}):
                self.assertEqual((notify._ntfy_url(), notify.channels()), (url, ["ntfy"] if url else []))


class Rpc(unittest.TestCase):
    def test_first_try_is_the_configured_one(self):
        with patch.dict("os.environ", {"BNB_RPC_URL": "https://own.example"}):
            self.assertEqual(rpc_switch.choice("bnb", 0), {})
            seen = [rpc_switch.choice("bnb", n).get("BNB_RPC_URL") for n in range(1, 8)]
        self.assertGreater(len(set(seen)), 2)
        self.assertNotIn("https://own.example", seen)

    def test_only_inside_one_trade(self):
        with rpc_switch.using("elysium", 1) as env:
            self.assertEqual(execution.child_env({"ELYSIUM_RPC_URL": "a"})["ELYSIUM_RPC_URL"], env["ELYSIUM_RPC_URL"])
        self.assertEqual(execution.child_env({"ELYSIUM_RPC_URL": "a"})["ELYSIUM_RPC_URL"], "a")


class Cycle(Base):
    def test_a_slow_portfolio_does_not_refuse_the_stop(self):
        """Reading took 50 seconds: the second reading sets the clock of the pre-sign check."""
        store, asked = auto.Store(self.dir / "ink"), []
        store.set_rule("p1", {"sl": 20}, ROW, time.time())
        slow = {"rows": [dict(ROW)], "t": time.time() - 50}
        with patch.object(web, "run_trade_action", side_effect=lambda c, a, p, decision: asked.append(decision) or {"ok": True}):
            web._auto_cycle("ink", store, slow, slow, read_again=lambda: {"rows": [dict(ROW)], "t": time.time() - 50})
        self.assertLess(time.time() - asked[0]["t"], 5)
        self.assertEqual(store.view()["rules"]["p1"]["status"], "done")

    def test_a_portfolio_error_is_not_an_empty_wallet(self):
        store = auto.Store(self.dir / "ink")
        store.set_rule("p1", {"sl": 20}, ROW, time.time())
        for _ in range(3):
            web._auto_cycle("ink", store, {"rows": [], "error": "RPC"}, {}, read_again=lambda: {})
        self.assertEqual(store.view()["rules"]["p1"]["status"], "armed")


HASH = "0x" + "a" * 64


class DoubleOpen(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root, self.sent, self.now = Path(tmp.name), [], time.time()

    def first(self, chain="rh", stage="mint range", pool="0xP"):
        def execute():
            Path(execution.child_env({})["LP_EXEC_TRACE"]).write_text(json.dumps({"hash": HASH, "stage": stage, "confirmed": False}) + "\n")
            return execution.unknown("open")
        return execution.guarded(self.root, chain, "open", {"pool": pool, "usd": 100}, execute)

    def again(self, receipt, tx=None, chain="rh", pool="0xP", age=0, action="open"):
        clock = [self.now + age]

        def read(_, method, params):
            got = receipt if method == "eth_getTransactionReceipt" else tx
            if isinstance(got, Exception):
                raise got
            return got
        return pending_open.refusal(self.root, chain, action, {"pool": pool, "usd": 100}, read=read,
                                    sleep=lambda s: clock.__setitem__(0, clock[0] + s), clock=lambda: clock[0])

    def record(self, chain="rh"):
        return json.loads((self.root / chain / "execution.json").read_text())

    def test_landed_is_refused_once_without_a_lock(self):
        self.first()
        got = self.again({"transactionHash": HASH, "status": "0x1"})
        self.assertEqual((got["ok"], got["sent"], got["hashes"]), (False, False, [HASH]))
        self.assertFalse(self.record()["requiresAttention"])
        self.assertIsNone(self.again({"transactionHash": HASH, "status": "0x1"}))        # a second position on purpose

    def test_failed_goes_on_by_itself(self):
        self.first()
        self.assertIsNone(self.again({"transactionHash": HASH, "status": "0x0"}))

    def test_waiting_and_unreadable_are_refused_but_never_for_good(self):
        self.first()
        self.assertIn("masih dicek", self.again(None, {"hash": HASH}, age=120)["error"])
        self.assertIn("RPC nggak jawab", self.again(OSError())["error"])
        self.assertIsNone(self.again(OSError(), age=700))

    def test_only_the_same_pool_and_only_opens(self):
        self.first()
        ok = {"transactionHash": HASH, "status": "0x1"}
        self.assertIsNone(self.again(ok, pool="0xOther"))
        self.assertIsNone(self.again(ok, action="closeswap"))
        self.assertIsNone(self.again(ok, chain="bnb"))

    def test_an_approval_is_not_a_position(self):
        self.first(stage="approve token → Permit2")
        self.assertIsNone(self.again({"transactionHash": HASH, "status": "0x1"}))

    # --- EVM: a transaction that no node knows is not a failed one ---
    ME = "0x" + "1" * 40

    def lost(self, pool="0xP", nonce=7, tx=HASH, action="open", **row):
        def execute():
            Path(execution.child_env({})["LP_EXEC_TRACE"]).write_text(
                json.dumps({"nonce": nonce, "from": self.ME, "hash": tx, "stage": "mint", "confirmed": False, **row}) + "\n")
            return execution.unknown("open")
        return execution.guarded(self.root, "bnb", action, {"pool": pool, "usd": 100}, execute)

    def ask(self, mined=7, receipts=None, known=None, age=120, pool="0xP", no_history=False):
        """mined: the wallet's transactions in blocks. Returns (refusal, what the next open has to replace)."""
        clock, receipts = [self.now + age], receipts or {}

        def read(_, method, params):
            if method == "eth_getTransactionReceipt":
                got = receipts.get(params[0])
                return got.pop(0) if isinstance(got, list) else got
            if method == "eth_getTransactionCount":
                if no_history and params[1] != "latest":
                    raise RuntimeError("missing trie node")
                return hex(mined)
            return {"eth_blockNumber": hex(1000), "eth_getTransactionByHash": known}[method]
        got = pending_open.refusal(self.root, "bnb", "open", {"pool": pool, "usd": 100}, read=read,
                                   sleep=lambda s: clock.__setitem__(0, clock[0] + s), clock=lambda: clock[0])
        return got, execution.previous_tx.get()

    def test_a_lost_open_gives_its_nonce_to_the_next_one(self):
        self.lost()
        got, pin = self.ask()
        self.assertIsNone(got)                                                   # no extra click
        self.assertEqual(pin, {"from": self.ME, "nonce": 7, "hashes": [HASH]})
        self.assertEqual(json.loads(execution.child_env({})["LP_PREVIOUS_TX"]), pin)
        self.assertTrue(self.record("bnb")["requiresAttention"])                 # it was not proven, so it is not closed

    def test_another_transaction_on_its_nonce_is_the_proof(self):
        for no_history in (False, True):
            self.lost()
            self.assertEqual(self.ask(mined=8, no_history=no_history), (None, None))
            self.assertEqual(self.record("bnb")["status"], "expired")

    def test_it_lands_between_the_two_questions(self):
        self.lost()
        got, _ = self.ask(mined=8, receipts={HASH: [None, {"transactionHash": HASH, "status": "0x1"}]})
        self.assertIn("sudah masuk", got["error"])

    def test_waiting_ends_but_still_with_the_same_nonce(self):
        self.lost()
        self.assertIn("masih dicek", self.ask(known={"hash": HASH})[0]["error"])
        self.assertIn("masih dicek", self.ask(age=5)[0]["error"])
        self.assertEqual(self.ask(known={"hash": HASH}, age=700)[1]["nonce"], 7)

    def test_a_trade_in_between_does_not_make_it_forgotten(self):
        self.lost()
        refused = dict(ok=False, sent=False, retryable=True, error="harga lewat")
        execution.guarded(self.root, "bnb", "open", {"pool": "0xP"}, lambda: refused)
        execution.guarded(self.root, "bnb", "close", {"id": "9"}, lambda: {"ok": True})
        self.assertIsNone(self.ask(pool="0xOther")[1])
        self.assertEqual(self.ask()[1]["nonce"], 7)
        got, _ = self.ask(receipts={HASH: {"transactionHash": HASH, "status": "0x1"}})
        self.assertIn("sudah masuk", got["error"])
        self.assertEqual(self.ask(), (None, None))                               # said once

    def test_two_lost_ones_on_one_nonce_are_both_looked_up(self):
        second = "0x" + "b" * 64
        self.lost()
        self.lost(tx=second)
        self.assertEqual(self.ask()[1], {"from": self.ME, "nonce": 7, "hashes": [HASH, second]})
        got, _ = self.ask(mined=8, receipts={HASH: {"transactionHash": HASH, "status": "0x1"}})
        self.assertIn("sudah masuk", got["error"])

    def test_a_confirmed_one_on_that_nonce_clears_it(self):
        self.lost()
        second = "0x" + "b" * 64

        def execute():
            row = {"nonce": 7, "from": self.ME, "hash": second, "stage": "mint", "confirmed": False}
            Path(execution.child_env({})["LP_EXEC_TRACE"]).write_text(
                json.dumps(row) + "\n" + json.dumps({"hash": second, "stage": "mint", "confirmed": True}) + "\n")
            return {"ok": True, "hash": second}
        self.assertTrue(execution.guarded(self.root, "bnb", "open", {"pool": "0xP"}, execute)["ok"])
        self.assertEqual(self.record("bnb")["earlier"], [])
        self.assertEqual(self.ask(), (None, None))

    def test_an_approval_is_known_by_its_data_too(self):
        self.lost(approve=True)
        self.assertEqual(self.ask(receipts={HASH: {"transactionHash": HASH, "status": "0x1"}}), (None, None))

    def test_web_asks_before_it_sends(self):
        with patch.object(web, "DATA", self.root), patch.object(web, "practice_mode", return_value=False), patch.object(web, "_arena_before_trade"), \
                patch.object(web, "_arena_after_trade"), patch.object(web, "_new_position"), \
                patch.object(web.pending_open, "refusal", return_value=pending_open._refuse("x", [HASH])), \
                patch.object(web.execution, "guarded") as guarded:
            self.assertEqual(web._run_trade_action("rh", "open", {"pool": "0xP"}, None)["status"], "previous_open")
        guarded.assert_not_called()


if __name__ == "__main__":
    unittest.main()

"""A network hiccup must not cost a re-entry: the three failures of 2026-12-26, offline."""
import io
import json
import time
import unittest
import urllib.error
from pathlib import Path
from unittest.mock import patch

from dlmm_terminal import cli
from lp_terminal.adapters.solana import api, node
from lp_terminal import engines, web
from lp_terminal.cli import load_chain_config
from lp_terminal.core import auto, execution
from lp_terminal.tests.test_arena_web import Base

POOL, ID = "7DeX2UA4fMndc2J4ycDPxGKCJCDwejHM7hhEDyh9aosV", "sol-7DeX2UA4fM"
# what reenter.mjs printed at 19:09:02, two seconds after it started
EXPIRED = {"ok": False, "stage": "prepare", "status": "expired", "sent": False, "retryable": True,
           "error": "Blockhash kedaluwarsa sebelum pengiriman. Belum dikirim."}
DONE = {"ok": True, "mode": "reenter", "sent": True}


class Hiccup(Base):
    def trade(self, answers, action="reenter", auto_=True, before=None):
        """The real interlock around the real dispatcher; only Node is replaced."""
        calls = []

        def run(script, args, **_):
            calls.append(script)
            if before:
                before(execution.child_env({})["LP_EXEC_TRACE"])
            return dict(answers[min(len(calls), len(answers)) - 1])
        body = {"id": ID, "pool": POOL, "ids": ["a", "b", "c"], "_auto": auto_}
        with patch.object(engines, "ensure_solana", return_value=(object(), {})), patch.object(engines, "practice_mode", return_value=False), \
                patch.object(engines, "_sync_solana_env"), patch.object(node, "trade_wallet", return_value={"ok": True, "pubkey": "w"}), \
                patch.object(node, "run", side_effect=run), patch.object(engines.time, "sleep"):
            res = execution.guarded(self.dir, "solana", action, body,
                                    lambda: engines.execute_solana(action, body, "w", load_chain_config("solana")))
        return res, calls

    def test_expired_before_sending_is_tried_again(self):
        for action in ("reenter", "closeswap"):
            res, calls = self.trade([EXPIRED, DONE], action)
            self.assertEqual((res["ok"], calls), (True, ["reenter.mjs"] * 2))

    def test_after_three_tries_a_rule_waits_and_a_click_says_so(self):
        res, calls = self.trade([EXPIRED])
        self.assertEqual((len(calls), res["ok"], res["sent"], res["notReady"], res["reason"]), (3, False, False, True, "rpc_unsynced"))
        self.assertFalse(res.get("requiresAttention"))
        res, _ = self.trade([EXPIRED], auto_=False)
        self.assertNotIn("notReady", res)
        self.assertIn("Belum dikirim", res["error"])

    def test_nothing_is_repeated_once_something_may_be_sent(self):
        def signed(trace):
            with open(trace, "w") as f:
                f.write(json.dumps({"hash": "1" * 88, "stage": "close_position", "confirmed": False}) + "\n")

        def gate_closed(trace):
            Path(trace + ".expired").write_text("expired")
        for before in (signed, gate_closed):
            self.assertEqual(len(self.trade([EXPIRED, DONE], before=before)[1]), 1)
        for answer in ({**EXPIRED, "sent": True}, {**EXPIRED, "requiresAttention": True}, {**EXPIRED, "status": "price_moved"},
                       {**EXPIRED, "signatures": ["x"]}, {"ok": False, "sent": True, "status": "partial", "requiresAttention": True}):
            self.assertEqual(len(self.trade([answer, DONE])[1]), 1, answer)

    def test_no_trace_no_retry(self):
        self.assertFalse(engines._nothing_signed_yet())


class Hold(Base):
    def test_a_refused_check_keeps_the_waiting_time(self):
        store = auto.Store(self.dir / "solana")
        store.set_rule(ID, {"above": "reentry"}, {"pool": POOL}, time.time())
        row = {"id": ID, "pool": POOL, "symbol": "TAPP", "state": "above", "kind": "bid", "abovePct": 8, "valueUsd": 700, "pnlPct": 1, "feesUsd": 0}
        since, answers = time.time() - 500, []

        def cycle(res):
            store.patch(ID, {"outSince": since, "outSide": "above"})
            with patch.object(web, "run_trade_action", side_effect=lambda *a, **k: answers.append(a[1]) or dict(res)):
                web._auto_cycle("solana", store, {"rows": [row]}, {})
            return store.view()["rules"][ID]
        for reason in ("rpc_degraded", "rpc_unsynced"):
            rule = cycle(web.preflight.rejected(reason))
            self.assertEqual((rule["status"], rule["outSince"], rule.get("fails") or 0), ("armed", since, 0), reason)
        self.assertEqual(answers, ["reenter"] * 2)                  # no new hold time in between
        self.assertIsNone(cycle(web.preflight.rejected("invalid_pool")).get("outSince"))


class DataApi(Base):
    def setUp(self):
        super().setUp()
        self.clock, self.slept = 1000.0, []
        for p in (patch.object(api, "_quiet_until", 0.0), patch.object(api.time, "monotonic", side_effect=lambda: self.clock),
                  patch.object(api.time, "sleep", side_effect=self.sleep), patch.object(api.random, "uniform", return_value=0)):
            p.start()
            self.addCleanup(p.stop)

    def sleep(self, s):
        self.slept.append(s)
        self.clock += s

    @staticmethod
    def busy(after=None):
        return urllib.error.HTTPError("u", 429, "Too Many Requests", {"Retry-After": after} if after else {}, None)

    def test_429_waits_as_asked_and_goes_on(self):
        with patch.object(api, "urlopen", side_effect=[self.busy("5"), self.busy(), io.BytesIO(b'{"pools": []}')]):
            self.assertEqual(api.get("/x"), {"pools": []})
        self.assertEqual(self.slept, [5.0, 4.0])

    def test_a_busy_data_api_does_not_stop_trades(self):
        with patch.object(api, "urlopen", side_effect=lambda *a, **k: (_ for _ in ()).throw(self.busy())):
            with self.assertRaises(api.DataApiError) as err:
                api.get("/x")
        self.assertLessEqual(sum(self.slept), 15)
        for exc, trips in ((err.exception, False), (RuntimeError("HTTP Error 429"), True)):
            with patch.dict(web.preflight._until, {}, clear=True), patch.object(web.engines, "solana_portfolio", side_effect=exc):
                with self.assertRaises(RuntimeError):
                    web._fetch_portfolio_live("solana", "w", load_chain_config("solana"))
                self.assertEqual("solana" in web.preflight._until, trips)

    def test_the_open_list_is_asked_for_once(self):
        with patch.object(api, "open_portfolio", return_value=[]) as asked:
            list(cli.ticks_for_wallet("w", 0, []))
            asked.assert_not_called()


if __name__ == "__main__":
    unittest.main()

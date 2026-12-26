"""A re-entry starts its own PnL peak, and every close is explained in the portfolio. Offline."""
import json
import time
import unittest
from unittest.mock import patch

from lp_terminal import web
from lp_terminal.core import auto, last_closes
from lp_terminal.tests.test_arena_web import Base

POOL = "7DeX2UA4fMndc2J4ycDPxGKCJCDwejHM7hhEDyh9aosV"
ID = f"sol-{POOL[:10]}"
ROW = {"id": ID, "pool": POOL, "symbol": "TAPP", "state": "in", "kind": "bid", "valueUsd": 700, "feesUsd": 0}


class Peak(Base):
    def setUp(self):
        super().setUp()
        self.store = auto.Store(self.dir / "solana")
        swap = patch.dict(web.STORES, {"solana": self.store})
        swap.start()
        self.addCleanup(swap.stop)
        self.store.set_rule(ID, {"tp": 10, "beAt": 4, "trailStart": 5, "trailDrop": 2, "above": "reentry"}, {"pool": POOL}, time.time())

    def trade(self, action, result, params=None):
        with patch.object(web, "practice_mode", return_value=False), patch.object(web.execution, "guarded", return_value=result), \
                patch.object(web, "_alert"), patch.object(web, "_arena_after_trade"):
            return web.run_trade_action("solana", action, params or {"id": ID, "pool": POOL, "_auto": True})

    def test_the_new_position_is_not_sold_for_the_old_peak(self):
        calls, now = [], time.time()

        def execute(action, rule, row, decision):
            calls.append(action)
            return self.trade("reenter", {"ok": True, "newId": ID})
        up = {**ROW, "state": "above", "abovePct": 8, "pnlPct": 6.5}
        hold = auto.DEFAULT_GLOBAL["holdSec"]
        for at in (0, hold + 5):
            auto.run_once(self.store, [up], False, now + at, execute)
        self.assertEqual(calls, ["reentry"])
        auto.run_once(self.store, [{**ROW, "pnlPct": -0.35}], False, now + hold + 65, execute)
        rule = self.store.view()["rules"][ID]
        self.assertEqual((calls, rule["status"], rule["tp"], rule["beAt"], rule["peakPnlPct"]), (["reentry"], "armed", 10, 4, -0.35))

    def test_when_the_peak_is_kept(self):
        for action, result, kept in (("reenter", {"ok": False, "sent": False}, True), ("reenter", {"ok": True, "noop": True}, True),
                                     ("claim", {"ok": True}, True), ("closeswap", {"ok": False, "sent": True}, True),
                                     ("reenter", {"ok": False, "sent": True, "status": "partial"}, False), ("closeswap", {"ok": True}, False)):
            self.store.patch(ID, {"peakPnlPct": 6.5})
            self.trade(action, dict(result))
            self.assertEqual("peakPnlPct" in self.store.view()["rules"][ID], kept, (action, result))

    def test_opening_in_the_same_pool_starts_over(self):
        self.store.patch(ID, {"peakPnlPct": 6.5})
        self.trade("open", {"ok": True}, {"pool": POOL})
        self.assertNotIn("peakPnlPct", self.store.view()["rules"][ID])


class Closes(Base):
    def write(self, name, rows):
        path = self.dir / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text("".join(json.dumps(r) + "\n" for r in rows) + "broken\n")

    def test_reason_time_and_who(self):
        now = time.time()
        self.write("solana/" + auto.LOG, [{"ts": now - 5000, "symbol": "TAPP", "kind": "fire", "action": "exit", "reason": "old"},
                                          {"ts": now - 110, "symbol": "TAPP", "kind": "fire", "action": "exit", "reason": "breakeven stop"},
                                          {"ts": now - 105, "symbol": "HELP", "kind": "fire", "action": "exit", "reason": "other coin"}])
        self.write("journal.jsonl", [{"ts": now - 90000, "chain": "solana", "symbol": "OLD"}, {"ts": now - 300, "chain": "ink", "symbol": "INK"},
                                     {"ts": now - 200, "chain": "solana", "symbol": "HELP", "how": "closeswap", "auto": False, "pnlPct": 1.07},
                                     {"ts": now - 100, "chain": "solana", "symbol": "TAPP", "how": "closeswap", "auto": True, "pnlPct": -0.35}])
        rows = last_closes.recent(self.dir, "solana")
        self.assertEqual([(r["symbol"], r["auto"], r["why"], r["pnlPct"]) for r in rows], [("TAPP", True, "breakeven stop", -0.35), ("HELP", False, None, 1.07)])
        self.assertEqual(last_closes.recent(self.dir / "none", "solana"), [])

    def test_a_broken_note_never_blocks_the_portfolio(self):
        with patch.object(last_closes, "recent", side_effect=OSError("x")), patch.object(web.backlog, "error") as heard:
            self.assertEqual(web._recent_closes("solana"), [])
        heard.assert_called_once()


if __name__ == "__main__":
    unittest.main()

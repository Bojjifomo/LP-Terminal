"""Every new position starts with all auto rules off, on every chain and wherever it was opened. Offline."""
import time
import unittest
from unittest.mock import patch

from lp_terminal import web
from lp_terminal.core import auto
from lp_terminal.tests.test_arena_web import Base

POOL = "7DeX2UA4fMndc2J4ycDPxGKCJCDwejHM7hhEDyh9aosV"
ID = f"sol-{POOL[:10]}"
CHAINS = {"solana": ID, "rh": f"rh-{POOL[:10]}", "elysium": "v4-1", "bnb": "bnb-pcs-v3-10", "ink": "ink-velo-10"}


def row(*ids, gid=ID, pnl=0.0, **more):
    return {"id": gid, "pool": POOL, "symbol": "TAPP", "state": "in", "kind": "bid", "valueUsd": 500, "feesUsd": 0, "pnlPct": pnl,
            "positions": [{"tokenId": i} for i in ids], **more}


class NewPosition(Base):
    def setUp(self):
        super().setUp()
        self.now, self.sent, self.said = time.time(), [], []
        self.stores = {c: auto.Store(self.dir / c) for c in CHAINS}
        swap = patch.dict(web.STORES, self.stores)
        swap.start()
        self.addCleanup(swap.stop)
        for c, gid in CHAINS.items():
            self.stores[c].set_rule(gid, {"tp": 5, "sl": 20, "above": "reentry", "flip": "auto"}, {"pool": POOL}, self.now)

    def tick(self, r, after=0, chain="solana", partial=False, result=None):
        def execute(action, *_):
            self.sent.append(action)
            return result or {"ok": True}
        return auto.run_once(self.stores[chain], [r], partial, self.now + after, execute, say=self.said.append)

    def rule(self, chain="solana", gid=None):
        return self.stores[chain].view()["rules"][gid or CHAINS[chain]]

    def trade(self, action, result, chain="solana", **params):
        with patch.object(web, "practice_mode", return_value=False), patch.object(web.execution, "guarded", return_value=result), \
                patch.object(web, "_alert"), patch.object(web, "_arena_after_trade"):
            return web.run_trade_action(chain, action, {"id": CHAINS[chain], "pool": POOL, **params})

    def test_opened_on_the_website_between_two_checks(self):
        for chain, gid in CHAINS.items():
            self.tick(row("a", "b", "c", gid=gid, pnl=-22 + 5), chain=chain)
            self.tick(row("d", gid=gid, pnl=5.2), 60, chain=chain)
            self.assertEqual((self.sent, self.rule(chain)["status"]), ([], "done"), chain)
        self.assertEqual(len(self.said), len(CHAINS))
        self.assertIn("semua auto dimatiin", self.said[0])
        self.tick(row("d", pnl=9), 120)
        self.assertEqual(self.sent, [])

    def test_a_position_added_in_the_same_pool(self):
        self.tick(row("a", "b"))
        self.tick(row("a", "b", "d", pnl=6), auto.GROW_SEC + 5)
        self.assertEqual((self.sent, self.rule()["status"]), ([], "done"))

    def test_the_same_position_keeps_its_rule(self):
        self.tick(row("a", "b", "c"))
        self.tick(row("b", "a"), 60)                                 # a slice closed
        self.tick(row("a", "b", "c"), 300)                           # and read again
        self.tick(row(), 360)                                        # ids not readable
        self.assertEqual(self.rule()["status"], "armed")
        self.tick(row("a", "b", "c", pnl=5.1), 400)
        self.assertEqual(self.sent, ["exit"])

    def test_a_ladder_that_shows_up_slice_by_slice(self):
        self.tick(row("a"), partial=True)
        self.assertNotIn("pos", self.rule())
        self.tick(row("a", "b"), 30)
        self.tick(row("a", "b", "c"), 90)
        self.assertEqual((self.rule()["status"], self.rule()["pos"]), ("armed", ["a", "b", "c"]))

    def test_buttons_turn_it_off_at_once(self):
        for chain, gid in CHAINS.items():
            for action in ("reenter", "flip"):
                self.stores[chain].set_rule(gid, {"tp": 5}, {"pool": POOL}, self.now)
                self.trade(action, {"ok": True, "newId": gid}, chain)
                self.assertEqual(self.rule(chain)["status"], "done", (chain, action))
        self.stores["solana"].set_rule(ID, {"tp": 5}, {"pool": POOL}, self.now)
        self.trade("open", {"ok": True}, id=None)
        self.assertEqual(self.rule()["status"], "done")

    def test_a_moved_rule_is_off_under_the_new_id(self):
        self.stores["elysium"].move("v4-1", "v4-2", {})              # what the Elysium button does
        self.trade("reenter", {"ok": True, "newId": "v4-2"}, "elysium")
        self.assertEqual(self.rule("elysium", "v4-2")["status"], "done")

    def test_nothing_sent_changes_nothing(self):
        for action, result in (("reenter", {"ok": False, "sent": False}), ("reenter", {"ok": True, "noop": True}),
                               ("flip", {"ok": True, "dryRun": True}), ("claim", {"ok": True}), ("open", {"ok": False, "sent": False})):
            self.trade(action, dict(result))
            self.assertEqual(self.rule()["status"], "armed", (action, result))

    def test_auto_flip_and_reentry_run_once(self):
        g = {"holdSec": 0, "respectEntryCheck": False}
        for state, want, more in (("below", "flip", {}), ("above", "reentry", {"abovePct": 9})):
            self.sent.clear()
            self.stores["solana"].set_global(g)
            self.stores["solana"].set_rule(ID, {"tp": 5, "above": "reentry", "flip": "auto"}, {"pool": POOL}, self.now)
            self.stores["solana"].patch(ID, {"lastFire": None})
            self.tick(row("a", state=state, **more), result={"ok": True, "newId": ID})
            self.tick(row("d", pnl=6), 60)
            rule = self.rule()
            self.assertEqual((self.sent, rule["status"]), ([want], "done"))
            self.assertIn("semua auto dimatiin", rule["msg"])

    def test_resuming_a_half_done_reentry_does_not_guard_the_new_position(self):
        self.tick(row("a"))
        self.stores["solana"].patch(ID, {"status": "armed", "msg": "dilanjutkan manual"})
        self.tick(row("d", pnl=6), 600)
        self.assertEqual((self.sent, self.rule()["status"]), ([], "done"))

    def test_switching_it_on_again_works(self):
        self.tick(row("a"))
        self.tick(row("d"), 60)
        self.stores["solana"].set_rule(ID, {"tp": 10}, {"pool": POOL}, self.now + 90)
        self.tick(row("d", pnl=6), 120)
        self.assertEqual((self.sent, self.rule()["status"]), ([], "armed"))
        self.tick(row("d", pnl=10.5), 180)
        self.assertEqual(self.sent, ["exit"])


if __name__ == "__main__":
    unittest.main()

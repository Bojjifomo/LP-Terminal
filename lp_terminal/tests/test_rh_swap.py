"""RH swap: the chosen share reaches the executor as an exact amount, or nothing is sold. Offline."""
import unittest
from unittest.mock import patch

from lp_terminal.adapters.rh import engine as r_eng, node as r_node
from lp_terminal import engines
from lp_terminal.cli import load_chain_config

TOKEN, WALLET = "0x" + "ab" * 20, "0x" + "cd" * 20


class RhSwap(unittest.TestCase):
    def sell(self, body, balance=None, practice=False):
        with patch.object(engines, "ensure_rh", return_value=r_eng), patch.object(engines, "practice_mode", return_value=practice), patch.object(engines, "_sync_practice_env"), \
                patch.object(r_node, "trade_wallet", return_value={"ok": True, "address": WALLET}), \
                patch.object(r_eng, "cleanup_list", return_value=[{"token": TOKEN, "symbol": "ABC", "pool": "0x1"}]), \
                patch.object(r_eng.chain, "multicall", side_effect=[balance]) as read, patch.object(r_node, "run", return_value={"ok": True}) as run:
            res = engines.execute_rh("swap", {"token": TOKEN, **body}, WALLET, load_chain_config("rh"))
        self.args = run.call_args[0][1] if run.called else None
        if read.called:
            self.assertEqual(read.call_args[0][0], [(TOKEN, r_eng.chain.SEL["balanceOf"] + r_eng.chain.addr_word(WALLET))])
        return res, self.args and self.args[self.args.index("--amount") + 1], read.called

    def test_share_is_an_exact_amount(self):
        for pct, want in ((25, "250"), (50, "500"), (75, "750"), ("25", "250")):
            self.assertEqual(self.sell({"pct": pct}, ["0x" + f"{1000:064x}"])[1], want)
        self.assertEqual(self.sell({"pct": 50}, ["0x" + f"{2 ** 90 + 2:064x}"])[1], str(2 ** 89 + 1))

    def test_everything_and_claimed_amounts_work_as_before(self):
        for body in ({"pct": 100}, {}):
            self.assertEqual(self.sell(body)[1:], ("all", False))
        self.assertEqual(self.sell({"_raw": "77", "pct": 25})[1:], ("77", False))

    def test_a_share_that_cannot_be_worked_out_sells_nothing(self):
        cases = [({"pct": 25}, b) for b in (OSError("down"), [None], ["0x"], ["0x" + "0" * 64], [])]
        for body, balance in cases + [({"pct": p}, None) for p in (0, -5, 101, "x", float("nan"))]:
            res, amount, _ = self.sell(body, balance)
            self.assertEqual((res["ok"], res["sent"], amount), (False, False, None), (body, balance))

    def test_practice_simulates_the_same_share(self):
        self.assertEqual(self.sell({"pct": 25}, ["0x" + f"{1000:064x}"], practice=True)[1], "250")
        self.assertIn("--dry-run", self.args)


if __name__ == "__main__":
    unittest.main()

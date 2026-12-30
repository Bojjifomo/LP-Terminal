"""Solana swap: the chosen share reaches the executor, and the dialog names SOL, which is what it buys. Offline."""
import types
import unittest
from unittest.mock import patch

from lp_terminal.adapters.solana import node as d_node
from lp_terminal import engines, web
from lp_terminal.adapters.solana import adapter
from lp_terminal.cli import load_chain_config
from lp_terminal.core import chains

MINT, WALLET = "M" * 43, "W" * 43


def accounts(*raws):
    return {"value": [{"account": {"data": {"parsed": {"info": {"tokenAmount": {"amount": str(r), "decimals": 6}}}}}} for r in raws]}


class SolanaSwap(unittest.TestCase):
    def sell(self, body, rpc=None):
        with patch.object(engines, "ensure_solana", return_value=(object(), {})), patch.object(engines, "practice_mode", return_value=False), \
                patch.object(engines, "_sync_solana_env"), patch.object(d_node, "trade_wallet", return_value={"ok": True, "pubkey": WALLET}), \
                patch.object(adapter, "_sol_rpc", side_effect=[rpc]) as read, patch.object(d_node, "run", return_value={"ok": True}) as run:
            res = engines.execute_solana("swap", {"token": MINT, **body}, WALLET, load_chain_config("solana"))
        args = run.call_args[0][1] if run.called else None
        return res, args and (args[args.index("--amount") + 1] if "--amount" in args else "all"), read.called

    def test_share_is_an_exact_amount_over_all_accounts(self):
        for pct, want in ((25, "250"), (50, "500"), (75, "750"), (12.5, "125")):
            self.assertEqual(self.sell({"pct": pct}, accounts(600, 400))[1], want)
        self.assertEqual(self.sell({"pct": 50}, accounts(2 ** 63 + 2))[1], str(2 ** 62 + 1))

    def test_everything_and_claimed_amounts_work_as_before(self):
        for body in ({"pct": 100}, {}):
            self.assertEqual(self.sell(body)[1:], ("all", False))
        self.assertEqual(self.sell({"_raw": "77", "pct": 25})[1:], ("77", False))

    def test_a_share_that_cannot_be_worked_out_sells_nothing(self):
        for body, rpc in (({"pct": 25}, OSError("down")), ({"pct": 25}, accounts()), ({"pct": 25}, accounts(1)), ({"pct": 0}, None),
                          ({"pct": -5}, None), ({"pct": 101}, None), ({"pct": "x"}, None), ({"pct": float("nan")}, None)):
            res, amount, _ = self.sell(body, rpc)
            self.assertEqual((res["ok"], res["sent"], amount), (False, False, None), body)

    def test_quote_is_in_sol_for_the_same_amount(self):
        with patch.object(adapter, "_sol_rpc", return_value=accounts(600, 400)), patch.object(engines, "_last_sol_usd", return_value=200.0), \
                patch.object(adapter.jupiter, "quote", return_value={"amountOut": 2_000_000_000, "dexes": []}) as asked:
            r = adapter.SolanaAdapter("solana", web.DATA).swap_quote(WALLET, MINT, 25, 3)
        self.assertEqual(asked.call_args[0][:3], (MINT, adapter.WSOL_MINT, 250))
        self.assertEqual((r["quote"], r["kyber"]["out"], r["outUsd"]), ("SOL", 2.0, 400.0))

    def test_wallet_tokens_are_listed(self):
        rows = [{"mint": MINT, "symbol": "ABC", "raw": 5, "ui": 0.5, "valueUsd": 3.0}, {"mint": "N" * 43, "raw": 1, "ui": 1.0, "valueUsd": None}]
        with patch.object(engines, "_offline", return_value=False), patch.object(engines, "ensure_solana", return_value=(types.SimpleNamespace(leftovers=lambda w: {"rows": rows}), {})):
            got = engines.swap_tokens_for("solana", WALLET)
        self.assertEqual([(t["token"], t["symbol"], t["balance"], t["valueUsd"]) for t in got], [(MINT, "ABC", 0.5, 3.0), ("N" * 43, "NNNNNN", 1.0, 0.0)])

    def test_labels(self):
        self.assertEqual({k: chains.CHAINS[k]["swapLabel"].split(" → ")[1] for k in chains.CHAINS},
                         {"elysium": "USDC", "rh": "USDG/ETH", "solana": "SOL", "bnb": "USDT", "ink": "USDC", "xlayer": "USDT0"})


if __name__ == "__main__":
    unittest.main()

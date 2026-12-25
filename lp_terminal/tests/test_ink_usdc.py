"""Ink swaps always end in USDC, and a slow read is not described as an unfinished trade."""
import unittest
from unittest.mock import patch

from ink_terminal import engine
from lp_terminal import web
from lp_terminal.adapters.evm import adapter
from lp_terminal.core import chains

USDC = "0x2d270e6886d130d724215a266106e6832161eaed"


class InkUsdc(unittest.TestCase):
    def quote(self, chain):
        with patch.object(adapter, "_erc20_balance", return_value=10 ** 18), patch.object(adapter, "_erc20_decimals", return_value=18), \
                patch.object(adapter.kyber, "quote", return_value={"amountOut": 5_000_000, "dexes": [], "gasUsd": 0}) as asked:
            return web.ADAPTERS[chain].swap_quote("0x" + "1" * 40, "0x" + "2" * 40, 100, 1), asked.call_args[0]

    def test_quote_and_label_name_the_token_the_executor_buys(self):
        r, args = self.quote("ink")
        self.assertEqual((args[2].lower(), r["quote"], r["outUsd"]), (USDC, "USDC", 5.0))
        self.assertEqual(chains.CHAINS["ink"]["swapLabel"], "KyberSwap → USDC")

    def test_other_chains_keep_their_quote(self):
        r, args = self.quote("elysium")
        self.assertEqual((args[2], r["quote"]), (chains.CHAINS["elysium"]["contracts"]["usdc"], chains.CHAINS["elysium"]["defaultQuote"]))

    def test_slow_portfolio_read(self):
        with patch.object(engine, "offline", return_value=False), patch.object(engine, "run_ink", return_value={"ok": False, "status": "confirmation_unknown", "error": "Execution outcome unknown."}):
            with self.assertRaisesRegex(RuntimeError, "RPC Ink kelamaan jawab"):
                engine.portfolio("0x" + "1" * 40)


if __name__ == "__main__":
    unittest.main()

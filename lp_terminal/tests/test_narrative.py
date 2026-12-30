"""Token facts come from public sources only: no AI, nothing claimed that wasn't read."""
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import patch

from lp_terminal.core import narrative as N

TOK, OTHER = "0x" + "a" * 40, "0x" + "b" * 40


def pair(addr, liq, **k):
    return {"chainId": "robinhood", "baseToken": {"address": addr, "symbol": "CAT", "name": "Cat Coin"}, "liquidity": {"usd": liq},
            "volume": {"h24": 5000}, "marketCap": 2_000_000, "priceChange": {"h24": 12.5}, "pairCreatedAt": (time.time() - 7200) * 1000, **k}


class Facts(unittest.TestCase):
    def setUp(self):
        d = tempfile.TemporaryDirectory()
        self.addCleanup(d.cleanup)
        self.dir = Path(d.name)

    def run_it(self, pairs, twins=(), news=(), token=TOK, chain="rh"):
        def get(url, **_):
            r = {"pairs": list(twins)} if "/search?" in url else pairs
            if isinstance(r, Exception):
                raise r
            return r
        kw = {"side_effect": news} if isinstance(news, Exception) else {"return_value": list(news)}
        with patch.object(N, "http_json", get), patch.object(N, "_news", **kw):
            return N.research(self.dir, chain, token, "CAT")

    def test_facts_links_and_cache(self):
        r = self.run_it([pair(TOK.upper().replace("0X", "0x"), 9000, info={"websites": [{"url": "https://cat.xyz"}, {"url": "javascript:alert(1)"}]})],
                        news=[{"title": "Cat news", "url": "https://n.example/1", "at": time.time() - 3600}])
        self.assertTrue(r["ok"])
        for want in ("Cat Coin", "$2.0M", "$9.0K", "+12.5%", "2 jam", "Cat news", "nggak ketemu di hasil"):
            self.assertIn(want, r["text"])
        urls = [s["url"] for s in r["sources"]]
        self.assertIn("https://cat.xyz", urls)
        self.assertFalse([u for u in urls if not u.startswith("https://")])
        self.assertTrue(N.cached(self.dir, "rh", TOK)["cached"])
        self.assertIsNone(N.cached(self.dir, "ink", TOK))

    def test_a_bigger_token_with_the_same_ticker_is_pointed_out(self):
        r = self.run_it([pair(TOK, 9000)], twins=[pair(OTHER, 50_000), {**pair(OTHER, 9e9), "chainId": "base"}])
        self.assertIn("1 token lain", r["text"])
        self.assertIn("$50.0K. Lebih besar", r["text"])

    def test_a_failed_source_is_said_not_hidden(self):
        self.assertIn("**Berita:** gagal dicek", self.run_it([pair(TOK, 9000)], news=OSError("x"))["text"])
        r = self.run_it(OSError("down"))
        self.assertFalse(r["ok"])
        self.assertTrue(r["sources"])
        self.assertIsNone(N.cached(self.dir, "rh", TOK))

    def test_only_headlines_that_name_the_token(self):
        item = "<item><title>{}</title><link>https://n.example</link><pubDate>" + time.strftime("%a, %d %b %Y %H:%M:%S GMT", time.gmtime()) + "</pubDate></item>"
        feed = "<rss><channel>" + item.format("Cat Coin jumps") + item.format("Bitcoin category news") + "</channel></rss>"
        with patch.object(N.urllib.request, "urlopen") as u:
            u.return_value.__enter__.return_value.read.return_value = feed.encode()
            self.assertEqual([n["title"] for n in N._news("Cat Coin", "CAT")], ["Cat Coin jumps"])

    def test_unknown_token_and_solana_case(self):
        self.assertIn("belum ada di DexScreener", self.run_it([])["text"])
        self.assertIn("belum ada di DexScreener", self.run_it([pair("AbC", 1)], token="aBc", chain="solana")["text"])


if __name__ == "__main__":
    unittest.main()

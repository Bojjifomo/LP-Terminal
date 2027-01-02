"""Token narrative + rug-safety checks come from public sources only: no AI, nothing claimed that wasn't read."""
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import patch

from lp_terminal.core import narrative as N

TOK, OTHER = "0x" + "a" * 40, "0x" + "b" * 40
SOL_TOK = "So11111111111111111111111111111111111111112"


def pair(addr, liq, chain_id="robinhood", **k):
    base = {
        "chainId": chain_id,
        "baseToken": {"address": addr, "symbol": "CAT", "name": "Cat Coin"},
        "liquidity": {"usd": liq},
        "volume": {"h24": 5000},
        "marketCap": 2_000_000,
        "fdv": 2_000_000,
        "priceChange": {"h24": 12.5, "h1": 2.0},
        "txns": {"h24": {"buys": 80, "sells": 70}, "h1": {"buys": 10, "sells": 8}},
        "pairCreatedAt": (time.time() - 7200) * 1000,
    }
    base.update(k)
    return base


class Facts(unittest.TestCase):
    def setUp(self):
        d = tempfile.TemporaryDirectory()
        self.addCleanup(d.cleanup)
        self.dir = Path(d.name)

    def run_it(
        self,
        pairs,
        twins=(),
        news=(),
        token=TOK,
        chain="rh",
        gt_info=None,
        gt_tok=None,
        rugcheck=None,
        goplus=None,
        force=False,
    ):
        called = []

        def get(url, **_):
            called.append(url)
            if isinstance(pairs, Exception) and "dexscreener.com/token-pairs" in url:
                raise pairs
            if "dexscreener.com/latest/dex/search" in url:
                if isinstance(twins, Exception):
                    raise twins
                return {"pairs": list(twins)}
            if "dexscreener.com/token-pairs" in url:
                return pairs
            if "api.geckoterminal.com" in url and "/info" in url:
                if isinstance(gt_info, Exception):
                    raise gt_info
                return {"data": {"attributes": gt_info}} if gt_info is not None else {}
            if "api.geckoterminal.com" in url and "/search/pools" in url:
                if isinstance(twins, Exception):
                    raise twins
                return {"data": list(twins)}
            if "api.geckoterminal.com" in url and "/tokens/" in url:
                if isinstance(gt_tok, Exception):
                    raise gt_tok
                return gt_tok if gt_tok is not None else {}
            if "api.rugcheck.xyz" in url:
                if isinstance(rugcheck, Exception):
                    raise rugcheck
                return rugcheck if rugcheck is not None else {}
            if "api.gopluslabs.io" in url:
                if isinstance(goplus, Exception):
                    raise goplus
                return {"code": 1, "result": {token.lower(): goplus}} if goplus is not None else {"code": 1, "result": {}}
            raise AssertionError(f"unexpected URL: {url}")

        kw = {"side_effect": news} if isinstance(news, Exception) else {"return_value": list(news)}
        with patch.object(N, "http_json", get), patch.object(N, "_news", **kw):
            res = N.research(self.dir, chain, token, "CAT", force=force)
        self.called = called
        return res

    def test_facts_links_cache_and_force_refresh(self):
        r = self.run_it(
            [pair(TOK.upper().replace("0X", "0x"), 90_000, info={"websites": [{"url": "https://cat.xyz"}, {"url": "javascript:alert(1)"}]})],
            news=[{"title": "Cat news", "url": "https://n.example/1", "at": time.time() - 3600}],
        )
        self.assertTrue(r["ok"])
        self.assertEqual(r["v"], N.SCHEMA_VERSION)
        for want in ("Cat Coin", "$2.0M", "$90.0K", "+12.5%", "2 jam", "Cat news", "nggak ketemu di hasil"):
            self.assertIn(want, r["text"])
        urls = [s["url"] for s in r["sources"]]
        self.assertIn("https://cat.xyz", urls)
        self.assertTrue(any("x.com/search" in u and "rug" in u for u in urls))
        self.assertFalse([u for u in urls if not u.startswith("https://")])
        # Unaudited chain (rh) must never falsely claim RENDAH
        self.assertFalse(r["risk"]["audited"])
        self.assertEqual(r["risk"]["level"], "WASPADA")

        # Cached hit on repeat without force
        hit = N.cached(self.dir, "rh", TOK)
        self.assertTrue(hit["cached"])
        self.assertIsNone(N.cached(self.dir, "ink", TOK))
        r2 = self.run_it(OSError("should-not-call"), force=False)
        self.assertTrue(r2["cached"])
        self.assertEqual(self.called, [])

        # force=True bypasses cache
        r3 = self.run_it([pair(TOK, 120_000)], force=True)
        self.assertFalse(r3.get("cached"))
        self.assertIn("$120.0K", r3["text"])

    def test_a_bigger_token_with_the_same_ticker_is_flagged_danger(self):
        r = self.run_it([pair(TOK, 9000)], twins=[pair(OTHER, 50_000), {**pair(OTHER, 9e9), "chainId": "base"}])
        self.assertIn("1 token lain", r["text"])
        self.assertIn("$50.0K. Lebih besar", r["text"])
        self.assertEqual(r["risk"]["level"], "BAHAYA")
        self.assertIn("bigger_twin", [f["key"] for f in r["risk"]["flags"]])

    def test_a_failed_source_is_said_not_hidden(self):
        r_news = self.run_it([pair(TOK, 90_000)], news=OSError("x"))
        self.assertIn("**Berita:** gagal dicek", r_news["text"])
        self.assertEqual(r_news["sourcesStatus"]["news"], "failed")
        self.assertIsNone(N.cached(self.dir, "rh", TOK))

        r_dex = self.run_it(OSError("down"))
        self.assertFalse(r_dex["ok"])
        self.assertTrue(r_dex["sources"])
        self.assertIsNone(N.cached(self.dir, "rh", TOK))

    def test_solana_rugcheck_catches_rug_signals_and_excludes_amm(self):
        rc_bad = {
            "mint": SOL_TOK,
            "rugged": False,
            "mintAuthority": "DevMintAuth111",
            "freezeAuthority": "DevFreezeAuth111",
            "tokenMeta": {"mutable": True},
            "graphInsidersDetected": 2,
            "totalHolders": 32,
            "knownAccounts": {
                "PoolVault1": {"name": "Meteora DLMM Pool", "type": "AMM"},
            },
            "topHolders": [
                {"address": "PoolVault1", "owner": "PoolVault1", "pct": 45.0},
                {"address": "Whale1", "owner": "Whale1", "pct": 25.0, "insider": True},
                {"address": "Whale2", "owner": "Whale2", "pct": 30.0},
            ],
            "markets": [{"lp": {"lpLockedPct": 5.0}}],
        }
        r = self.run_it(
            [pair(SOL_TOK, 80_000, chain_id="solana", pairCreatedAt=(time.time() - 86400 * 3) * 1000,
                  info={"websites": [{"url": "https://solcat.xyz"}]})],
            token=SOL_TOK,
            chain="solana",
            rugcheck=rc_bad,
        )
        self.assertTrue(r["ok"])
        self.assertTrue(r["risk"]["audited"])
        self.assertEqual(r["risk"]["level"], "BAHAYA")
        keys = {f["key"]: f["sev"] for f in r["risk"]["flags"]}
        self.assertEqual(keys["mint_auth"], "danger")
        self.assertEqual(keys["freeze_auth"], "danger")
        self.assertEqual(keys["insiders"], "danger")
        self.assertEqual(keys["whale_single"], "danger")
        self.assertEqual(keys["top10_high"], "danger")
        self.assertEqual(keys["mutable_meta"], "warn")
        self.assertEqual(keys["lp_lock"], "warn")
        # AMM 45% must be excluded from top-10 calculation (25 + 30 = 55%, NOT 100%)
        self.assertAlmostEqual(r["story"]["top10Pct"], 55.0, places=1)
        self.assertTrue(any("rugcheck.xyz/tokens/" in s["url"] for s in r["sources"]))

    def test_solana_clean_audited_token_gets_rendah(self):
        rc_ok = {
            "mint": SOL_TOK,
            "rugged": False,
            "mintAuthority": None,
            "freezeAuthority": None,
            "tokenMeta": {"mutable": False},
            "graphInsidersDetected": 0,
            "totalHolders": 4200,
            "knownAccounts": {"Pool1": {"name": "Raydium AMM", "type": "AMM"}},
            "topHolders": [
                {"address": "Pool1", "owner": "Pool1", "pct": 35.0},
                {"address": "H1", "owner": "H1", "pct": 4.0},
                {"address": "H2", "owner": "H2", "pct": 3.5},
            ],
            "markets": [{"lp": {"lpLockedPct": 98.0}}],
        }
        r = self.run_it(
            [pair(SOL_TOK, 250_000, chain_id="solana", pairCreatedAt=(time.time() - 86400 * 5) * 1000,
                  info={"websites": [{"url": "https://solcat.xyz"}]})],
            token=SOL_TOK,
            chain="solana",
            rugcheck=rc_ok,
        )
        self.assertTrue(r["risk"]["audited"])
        self.assertEqual(r["risk"]["level"], "RENDAH")
        self.assertAlmostEqual(r["story"]["top10Pct"], 7.5, places=1)

    def test_evm_goplus_honeypot_tax_and_closed_source(self):
        gp_bad = {
            "is_honeypot": "1",
            "honeypot_with_same_creator": "1",
            "is_open_source": "0",
            "buy_tax": "0.06",
            "sell_tax": "0.25",
            "cannot_sell_all": "1",
            "hidden_owner": "1",
            "is_mintable": "1",
            "creator_percent": "0.22",
            "holder_count": "120",
        }
        r = self.run_it(
            [pair(TOK, 80_000, chain_id="bsc", pairCreatedAt=(time.time() - 86400 * 4) * 1000,
                  info={"websites": [{"url": "https://cat.xyz"}]})],
            chain="bnb",
            goplus=gp_bad,
        )
        self.assertTrue(r["risk"]["audited"])
        self.assertEqual(r["risk"]["level"], "BAHAYA")
        keys = {f["key"]: f["sev"] for f in r["risk"]["flags"]}
        for k in ("honeypot", "hp_creator", "closed_source", "sell_tax", "cannot_sell_all", "hidden_owner", "dev_hold"):
            self.assertEqual(keys[k], "danger")
        self.assertEqual(keys["buy_tax"], "warn")
        self.assertEqual(keys["mintable"], "warn")
        self.assertTrue(any("gopluslabs.io/token-security/56/" in s["url"] for s in r["sources"]))

    def test_evm_goplus_clean_token_gets_rendah(self):
        gp_ok = {
            "is_honeypot": "0",
            "is_open_source": "1",
            "buy_tax": "0",
            "sell_tax": "0",
            "is_mintable": "0",
            "holder_count": "1850",
            "holders": [
                {"address": "0x" + "0" * 40, "percent": "0.50", "is_contract": 0, "is_locked": 0},
                {"address": "0x" + "1" * 40, "percent": "0.04", "is_contract": 0, "is_locked": 0},
            ],
            "lp_holders": [
                {"address": "0x" + "d" * 40, "percent": "0.95", "is_locked": 1},
            ],
        }
        r = self.run_it(
            [pair(TOK, 150_000, chain_id="bsc", pairCreatedAt=(time.time() - 86400 * 10) * 1000,
                  info={"websites": [{"url": "https://cat.xyz"}]})],
            chain="bnb",
            goplus=gp_ok,
        )
        self.assertTrue(r["risk"]["audited"])
        self.assertEqual(r["risk"]["level"], "RENDAH")
        self.assertAlmostEqual(r["story"]["top10Pct"], 4.0, places=1)

    def test_xlayer_gecko_only_uses_geckoterminal_and_goplus(self):
        gt_tok = {
            "data": {
                "attributes": {
                    "name": "XCat",
                    "symbol": "CAT",
                    "market_cap_usd": "800000",
                    "fdv_usd": "900000",
                    "total_reserve_in_usd": "60000",
                    "volume_usd": {"h24": "120000"},
                }
            },
            "included": [
                {
                    "type": "pool",
                    "attributes": {
                        "pool_created_at": "2026-12-01T00:00:00Z",
                        "reserve_in_usd": "60000",
                        "price_change_percentage": {"h1": "1.5", "h24": "8.0"},
                        "transactions": {"h1": {"buys": 12, "sells": 10}, "h24": {"buys": 140, "sells": 120}},
                    },
                }
            ],
        }
        gt_info = {
            "description": "Community meme token on X Layer.",
            "categories": ["Meme", "X Layer"],
            "gt_score": 78.0,
            "holders": {"count": 640, "distribution_percentage": {"top_10": "18.5"}},
            "websites": ["https://xcat.example"],
            "twitter_handle": "xcat_okx",
        }
        gp_ok = {"is_honeypot": "0", "is_open_source": "1", "buy_tax": "0", "sell_tax": "0", "is_mintable": "0"}
        r = self.run_it(
            pairs=AssertionError("DexScreener must not be called on xlayer"),
            chain="xlayer",
            gt_tok=gt_tok,
            gt_info=gt_info,
            goplus=gp_ok,
        )
        self.assertTrue(r["ok"])
        self.assertFalse(any("dexscreener.com" in u for u in self.called))
        self.assertIn("XCat", r["text"])
        self.assertIn("Community meme token on X Layer.", r["text"])
        self.assertEqual(r["story"]["gtScore"], 78.0)
        self.assertEqual(r["risk"]["level"], "RENDAH")
        self.assertTrue(any(u["url"] == "https://x.com/xcat_okx" for u in r["sources"]))

    def test_market_microstructure_rug_heuristics(self):
        sus = pair(
            TOK,
            8_000,
            marketCap=1_000_000,  # liq/mcap = 0.8% (<2%)
            fdv=4_000_000,        # 4x mcap
            priceChange={"h1": -42.0, "h24": -70.0},
            txns={"h24": {"buys": 40, "sells": 0}, "h1": {"buys": 10, "sells": 0}},
            boosts={"active": 10},
        )
        r = self.run_it([sus])
        self.assertEqual(r["risk"]["level"], "BAHAYA")
        keys = {f["key"] for f in r["risk"]["flags"]}
        for want in ("zero_sells", "crash_1h", "thin_liq_mcap", "fdv_gap", "very_new", "boost_no_site"):
            self.assertIn(want, keys)

    def test_only_headlines_that_name_the_token(self):
        item = "<item><title>{}</title><link>https://n.example</link><pubDate>" + time.strftime("%a, %d %b %Y %H:%M:%S GMT", time.gmtime()) + "</pubDate></item>"
        feed = "<rss><channel>" + item.format("Cat Coin jumps") + item.format("Bitcoin category news") + "</channel></rss>"
        with patch.object(N.urllib.request, "urlopen") as u:
            u.return_value.__enter__.return_value.read.return_value = feed.encode()
            self.assertEqual([n["title"] for n in N._news("Cat Coin", "CAT")], ["Cat Coin jumps"])

    def test_unknown_token_and_solana_case(self):
        self.assertIn("belum ada di DexScreener", self.run_it([])["text"])
        self.assertIn("belum ada di DexScreener", self.run_it([pair("AbC", 1, chain_id="solana")], token="aBc", chain="solana")["text"])


if __name__ == "__main__":
    unittest.main()

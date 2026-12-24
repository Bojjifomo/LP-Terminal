"""DLMM Pro wallets: who is known, position shape, profiles, buckets, polling rules. No network."""
import base64
import json
import os
import tempfile
import threading
import unittest
from pathlib import Path
from unittest.mock import patch

from dlmm_pro import api, engine, wallets
from lp_terminal.core import ta_range
from lp_terminal.tests.test_dlmm_pro import COIN, NOW, POOL, SOL_WALLET, TWIN, USDC, WALLET, api_pool


def money(x, y):
    return {"token_x": {"usd": x}, "token_y": {"usd": y}, "total": {"usd": x + y}}


def position(pid="p1", dep=(0.0, 100.0), pnl=2.0, lo=0.5, hi=1.0, opened=NOW - 3600, held=600, x=COIN, y=engine.SOL, **over):
    return {"position_address": pid, "token_x": x, "token_y": y, "opening_ranges": [{"min_price": lo, "max_price": hi}], "all_time_deposits": money(*dep), "all_time_fees": money(0, 1.0),
            "all_time_withdrawals": money(0, 0), "pnl_usd": pnl, "pnl_pct_change": pnl, "created_at": opened, "closed_at": opened + held, **over}


def group(pool=POOL, closed=3, pnl=6.0, dep=300.0, last=NOW - 60, **over):
    return {"pool_address": pool, "token_x": COIN, "token_y": engine.SOL, "positions_closed": closed, "pnl_usd": pnl, "all_time_deposits": money(0, dep), "all_time_fees": money(0, 1.0), "last_activity_at": last, **over}


def entry(w=WALLET, **over):
    return {"wallet": w, "whitelisted": True, "account_type": "EOA", "closed_positions": 40, "all_time_deposits_usd": 5000.0, "last_activity_at": NOW - 60, **over}


class Base(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.now, self.asked, self.answers = NOW, [], {}
        for p in (patch.dict(os.environ, {"LP_OFFLINE": "1"}), patch.object(engine, "fetch", self.fetch), patch.object(wallets, "_SLOT", {})):
            p.start()
            self.addCleanup(p.stop)
        self.data = Path(tmp.name)
        self.s = wallets.store_for(self.data)
        self.s.clock = lambda: self.now

    def fetch(self, venue, path, **params):
        self.asked.append((path, params.get("status")))
        got = self.answers[(path, params.get("status"))] if (path, params.get("status")) in self.answers else self.answers[path]
        if isinstance(got, Exception):
            raise got
        return got

    def wallet(self, w=WALLET, closed=(), opened=()):
        """closed / opened: [(group, [positions])]"""
        for status, groups in (("closed", closed), ("open", opened)):
            self.answers[(f"wallets/{w}/positions/pools", status)] = {"data": [g for g, _ in groups], "pages": 1, "total": len(groups)}
            for g, ps in groups:
                self.answers[(f"wallets/{w}/positions/pools/{g['pool_address']}", status)] = {"data": ps}

    def directory(self, *rows):
        with patch.object(wallets, "read_directory", lambda: {"wallets": list(rows), "generated_at_utc": "2026-12-24T11:41:54Z"}):
            self.s.refresh_directory()

    def get(self, path, **args):
        return api.handle("GET", "/api/pro/" + path, args, self.data)[0]


class Shape(unittest.TestCase):
    def test_depth_slices_and_side(self):
        p = position(opening_ranges=[{"min_price": 0.75, "max_price": 1.0}, {"min_price": 0.5, "max_price": 0.75}])
        self.assertEqual(wallets.shape(p), {"depth": 50.0, "n": 2, "quote": 1.0, "dep": 100.0})
        self.assertEqual(wallets.shape(position(dep=(25.0, 75.0)))["quote"], 0.75)

    def test_quote_on_side_x(self):
        self.assertEqual(wallets.shape(position(x=engine.SOL, y=COIN, dep=(100.0, 0.0)))["quote"], 1.0)

    def test_unusable_positions(self):
        self.assertIsNone(wallets.shape(position(y=TWIN)))
        self.assertIsNone(wallets.shape(position(opening_ranges=[])))
        self.assertIsNone(wallets.shape(position(lo=0)))

    def test_mispriced_results_are_not_sane(self):
        self.assertEqual([wallets.sane(*x) for x in ((50, 100), (-100, 100), (101, 100), (6000, 1e6), (None, 100), (1, 0))], [True, True, False, False, False, False])


class Profile(unittest.TestCase):
    def label(self, results):
        return wallets.profile(results, [])["label"]

    def test_labels(self):
        self.assertEqual(self.label([(10.0, 100.0, 1, 1)] * 12), "good")
        self.assertEqual(self.label([(-1.0, 100.0, 1, 1)] * 11 + [(90.0, 100.0, 1, 1)]), "mixed")   # one lucky pool is not consistency
        self.assertEqual(self.label([(-10.0, 100.0, 1, 1)] * 6), "bad")
        self.assertEqual(self.label([(10.0, 100.0, 1, 1)] * 3), "few")

    def test_a_mispriced_pool_changes_nothing_but_the_count(self):
        clean = [(10.0, 100.0, 1, 1)] * 12
        a, b = wallets.profile(clean, []), wallets.profile(clean + [(9e5, 100.0, 1, 1)], [])
        self.assertEqual((a["pnl"], b["pnl"], b["skipped"]), (120.0, 120.0, 1))


class Buckets(unittest.TestCase):
    def pos(self, w, pnl, hold, n=3):
        return [{"w": w, "pnl": pnl, "dep": 100.0, "hold": hold, "depth": 50.0, "age": 1.0, "quote": 1.0, "poolFee": 1.5}] * n

    def cut(self, positions, key="hold"):
        return next(c for c in wallets.cuts(positions) if c["key"] == key)

    def test_the_middle_wallet_decides(self):
        many = [p for i in range(24) for p in self.pos(f"a{i}", 1.0, 5)] + self.pos("whale", -90.0, 5, 500)
        row = self.cut(many)["rows"][1]
        self.assertEqual((row["wallets"], row["enough"], row["roi"]), (25, True, 1.0))

    def test_best_needs_enough_wallets_and_a_rival(self):
        a = [p for i in range(24) for p in self.pos(f"a{i}", 1.0, 5)]
        self.assertIsNone(self.cut(a)["best"])
        b = [p for i in range(24) for p in self.pos(f"b{i}", 2.0, 20)]
        self.assertEqual(self.cut(a + b)["best"], "10 mnt – 30 mnt")
        thin = [p for i in range(5) for p in self.pos(f"c{i}", 50.0, 45)]
        self.assertEqual(self.cut(a + b + thin)["best"], "10 mnt – 30 mnt")
        losing = [p for i in range(48) for p in self.pos(f"d{i}", -1.0 - i % 2, 5 if i % 2 else 20)]
        self.assertIsNone(self.cut(losing)["best"])

    def test_every_position_lands_in_one_bucket(self):
        ps = [{"w": "a", "pnl": 1.0, "dep": 100.0, "hold": h, "depth": min(h, 100), "age": h, "quote": q, "poolFee": f} for h, q, f in ((0, 0, 0), (2, 0.02, 0.9), (1e6, 1, 100), (720, 0.98, 5))]
        self.assertEqual([sum(r["n"] for r in c["rows"]) for c in wallets.cuts(ps)], [4] * 5)


class Known(Base):
    def test_nothing_runs_before_the_tab_is_opened(self):
        self.assertEqual(wallets.step(self.s), 3600)
        self.assertFalse(self.s.started)
        self.assertEqual(self.asked, [])
        self.assertTrue(self.get("wallets")["ok"])
        self.assertTrue(self.s.started)

    def test_directory_rows_are_checked(self):
        self.s.look()
        self.directory(entry(), entry("<img src=x>"), entry(COIN, all_time_deposits_usd=None, last_activity_at=None), {"whitelisted": True}, entry(TWIN, account_type="PDA"))
        rows = {r["wallet"]: r for r in self.get("wallets")["rows"]}
        self.assertEqual(set(rows), {WALLET, COIN, TWIN})
        self.assertTrue(rows[TWIN]["program"])
        self.assertEqual([r["w"] for r in self.s.tracked()], [WALLET])                 # active wallets only

    def test_an_empty_directory_keeps_the_old_list(self):
        self.s.look()
        self.directory(entry())
        with self.assertRaises(engine.ProError):
            self.directory()
        self.assertEqual(self.get("wallets")["total"], 1)

    def test_a_refresh_keeps_favourites_and_profiles(self):
        self.s.look()
        self.directory(entry())
        self.wallet(closed=[(group(), [position()])])
        self.s.refresh_history(WALLET)
        api.handle("POST", "/api/pro/wallets/fav", {"wallet": WALLET, "on": True}, self.data)
        self.directory(entry(closed_positions=1))
        r = self.get("wallets")["rows"][0]
        self.assertEqual((r["fav"], r["closed"], r["profile"]["sample"]), (True, 40, 1))

    def test_new_wallets_come_from_the_chain(self):
        self.s.look()
        raw = {m: base64.b64encode(bytes([i]) * 32).decode() for i, m in enumerate("abc", 1)}
        mint = {m: wallets.b58(base64.b64decode(v)) for m, v in raw.items()}
        chain, owners = ["a"], {mint["b"]: WALLET, mint["c"]: None}

        def call(method, params):
            if method == "getProgramAccounts":
                return [{"account": {"data": [raw[m], "base64"]}} for m in chain]
            if method == "getSignaturesForAddress":
                return [{"signature": "new"}, {"signature": params[0]}]
            who = owners[params[0]]
            return {"meta": {"postTokenBalances": [{"mint": params[0], "owner": who}] if who else []}}
        self.assertEqual(self.s.discover(call, lambda s: None), 0)                      # baseline: the directory covers these
        chain[:] = ["a", "b", "c"]
        self.assertEqual(self.s.discover(call, lambda s: None), 1)
        self.assertEqual([r["w"] for r in self.s.tracked()], [WALLET])
        self.assertEqual(set(self.s.kv("mints")), {mint["a"], mint["b"]})               # "c" had no owner yet: tried again next time

    def test_a_slow_rpc_ends_the_search_early(self):
        self.s.look()
        self.s.put(mints=[])
        raw = [base64.b64encode(bytes([i]) * 32).decode() for i in range(1, 6)]
        for problem in (TimeoutError(), ta_range.RateLimited()):
            asked = []

            def call(method, params):
                asked.append(method)
                if method == "getProgramAccounts":
                    return [{"account": {"data": [r, "base64"]}} for r in raw]
                raise problem
            self.assertEqual(self.s.discover(call, lambda s: None), 0)
            self.assertEqual(len(asked), 2)
        self.assertEqual(self.s.discover(lambda m, p: [{"account": {"data": [r, "base64"]}} for r in raw], lambda s: self.fail("over budget"), budget=-1), 0)
        self.assertEqual(self.s.kv("mints"), [])

    def test_base58(self):
        self.assertEqual(engine.address(wallets.b58(b"\0" + b"\x07" * 31))[0], "1")


class History(Base):
    def setUp(self):
        super().setUp()
        self.s.look()

    def test_profile_from_the_api(self):
        self.answers["pools"] = {"data": [api_pool(created_at=(NOW - 3 * 3600) * 1000)], "pages": 1}
        self.s.refresh_pools()
        self.wallet(closed=[(group(), [position("a", pnl=4.0), position("b", pnl=-20.0), position("tiny", dep=(0, 1.0)), position("glitch", pnl=1e6)])])
        d = self.get("wallet", wallet=WALLET)
        p = d["profile"]
        self.assertEqual((p["sample"], p["size"], p["hold"], p["depth"], p["poolAge"], p["worstPct"], p["quoteOnly"]), (2, 100.0, 10.0, 50.0, 2.0, -20.0, 100.0))
        self.assertEqual((d["source"], len(d["recent"]), d["recent"][0]["symbol"]), ("manual", 2, "ABC/SOL"))

    def test_only_changed_pools_are_read_again(self):
        self.wallet(closed=[(group(), [position("a")]), (group(TWIN), [position("b")])])
        self.s.refresh_history(WALLET)
        self.wallet(closed=[(group(closed=4), [position("a"), position("c")]), (group(TWIN), [position("b")])])
        self.asked.clear()
        self.s.refresh_history(WALLET)
        self.assertEqual([p for p, _ in self.asked], [f"wallets/{WALLET}/positions/pools", f"wallets/{WALLET}/positions/pools/{POOL}"])
        self.assertEqual(self.get("wallets")["rows"][0]["profile"]["sample"], 3)

    def test_offline_or_broken_api_is_said_out_loud(self):
        self.answers[f"wallets/{WALLET}/positions/pools"] = engine.ProError("Mode offline.")
        self.assertEqual(self.get("wallet", wallet=WALLET), {"ok": False, "error": "Riwayat nggak ke-refresh: Mode offline."})
        self.assertFalse(self.get("wallet", wallet="5" * 88)["ok"])

    def test_a_failed_refresh_keeps_what_is_known(self):
        self.wallet(closed=[(group(), [position()])])
        self.s.refresh_history(WALLET)
        self.answers = {f"wallets/{WALLET}/positions/pools": OSError("down")}
        d = self.get("wallet", wallet=WALLET, force="1")
        self.assertEqual((d["ok"], d["profile"]["sample"], len(d["notes"]), d["open"]), (True, 1, 2, None))


class Rounds(Base):
    def setUp(self):
        super().setUp()
        self.s.look()
        self.directory(entry(), entry(SOL_WALLET))
        for w in (WALLET, SOL_WALLET):
            self.wallet(w, closed=[(group(), [position(w + "c")])], opened=[({**group(), "pool": {"pool_price": 1.0}}, [position(w + "o", current_ranges=[{"min_price": 0.6, "max_price": 1.2}], out_of_range=False, unrealized_pnl={"balances": 99.0})])])
        self.answers["pools"] = {"data": [api_pool()], "pages": 1}
        self.s.put(at={"dir": NOW, "chain": NOW})
        self.call = lambda method, params: []

    def lives(self):
        return [p for p, s in self.asked if s == "open" and p.endswith("/pools")]

    def test_one_round_fills_the_tab(self):
        self.assertEqual(wallets.step(self.s, self.call), 15)
        d = self.get("wallets/live")
        self.assertEqual((d["total"], d["read"], d["pools"][0]["wallets"]), (2, 2, 2))
        r = d["rows"][0]
        self.assertEqual((r["symbol"], r["loPct"], r["hiPct"], r["depth"], r["quoteShare"], r["inRange"]), ("ABC/SOL", -40.0, 20.0, 50.0, 1.0, True))
        self.assertEqual(self.get("wallets", group="open")["total"], 2)
        self.assertEqual(self.get("wallets/stats", days="0")["positions"], 2)

    def test_favourites_every_minute_the_rest_every_five(self):
        wallets.step(self.s, self.call)
        api.handle("POST", "/api/pro/wallets/fav", {"wallet": WALLET, "on": True}, self.data)
        for wait, want in ((30, []), (31, [WALLET]), (239, [WALLET, SOL_WALLET])):
            self.now += wait
            self.s.watched = self.now
            self.asked.clear()
            wallets.step(self.s, self.call)
            self.assertEqual(sorted(p.split("/")[1] for p in self.lives()), sorted(want), wait)

    def test_nobody_looking_means_no_open_positions_are_read(self):
        self.now += wallets.WATCH_FOR + 1
        self.assertEqual(wallets.step(self.s, self.call), 300)
        self.assertEqual(self.lives(), [])
        self.assertEqual(self.get("wallets")["status"]["analysed"], 2)

    def test_a_rate_limit_stops_everything_for_a_minute(self):
        self.answers[(f"wallets/{WALLET}/positions/pools", "open")] = self.answers[(f"wallets/{SOL_WALLET}/positions/pools", "open")] = ta_range.RateLimited()
        wallets.step(self.s, self.call)
        self.asked.clear()
        self.assertEqual(wallets.step(self.s, self.call), 60)
        self.assertEqual(self.asked, [])
        self.assertIn("membatasi", self.get("wallets")["status"]["problem"])

    def test_one_broken_wallet_does_not_stop_the_others(self):
        self.answers[(f"wallets/{WALLET}/positions/pools", "closed")] = KeyError("odd")
        wallets.step(self.s, self.call)
        self.assertEqual(self.get("wallets")["status"]["analysed"], 1)
        self.asked.clear()
        wallets.step(self.s, self.call)
        self.assertEqual([p for p, s in self.asked if s == "closed"], [])
        self.now += 901
        wallets.step(self.s, self.call)
        self.assertEqual([p for p, s in self.asked if s == "closed"], [f"wallets/{WALLET}/positions/pools"])

    def test_reading_while_writing(self):
        errors = []

        def read():
            for _ in range(15):
                for path in ("wallets", "wallets/live", "wallets/stats"):
                    d = self.get(path)
                    if not d["ok"]:
                        errors.append(d)
        t = [threading.Thread(target=read) for _ in range(3)]
        [x.start() for x in t]
        for _ in range(10):
            wallets.step(self.s, self.call)
            self.directory(entry(), entry(SOL_WALLET))
        [x.join() for x in t]
        self.assertEqual(errors, [])


class Http(Base):
    def test_sorting_filters_and_bad_input(self):
        self.s.look()
        self.directory(entry(), entry(SOL_WALLET, whitelisted=False))
        with self.s.db(True) as c:
            c.execute("UPDATE wallets SET profile=? WHERE w=?", (json.dumps({"label": "bad", "pnl": -5}), SOL_WALLET))
        self.assertEqual([r["wallet"] for r in self.get("wallets")["rows"]], [SOL_WALLET, WALLET])       # analysed first
        self.assertEqual(self.get("wallets", group="access")["total"], 1)
        self.assertEqual(self.get("wallets", q=WALLET[:6].lower())["total"], 1)
        self.assertEqual(self.get("wallets", n="1")["total"], 2)
        for bad in ({"sort": "x"}, {"group": "x"}):
            self.assertFalse(self.get("wallets", **bad)["ok"])
        self.assertFalse(self.get("wallets/stats", days="3")["ok"])
        self.assertEqual(self.get("wallets/nope"), {"ok": False, "error": "not found"})
        self.assertFalse(api.handle("POST", "/api/pro/wallets/fav", {"wallet": "x", "on": True}, self.data)[0]["ok"])

    def test_no_private_wallet_setting_is_read(self):
        text = Path(wallets.__file__).read_text(encoding="utf-8")
        self.assertNotIn("PRIVATE_KEY", text)
        self.assertNotIn("SOLANA_WALLET", text)
        self.assertNotIn("sendTransaction", text)

    def test_majors_stay_out_of_the_buckets(self):
        self.s.look()
        self.answers["pools"] = {"data": [api_pool(x=engine.SOL, y=USDC)], "pages": 1}
        self.s.refresh_pools()
        self.wallet(closed=[(group(), [position(x=engine.SOL, y=USDC)])])
        self.s.refresh_history(WALLET)
        self.assertEqual(self.get("wallets/stats", days="0")["positions"], 0)


if __name__ == "__main__":
    unittest.main()

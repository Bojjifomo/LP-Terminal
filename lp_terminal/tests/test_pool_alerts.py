"""Pool alerts: both hours must pay, a token is told once, and nothing here can stop a scan or open a position."""
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from lp_terminal import web
from lp_terminal.core import backlog, notify, pool_alerts as pa


def row(pool="p1", h1=20, h24=15, tvl=9000, level="OPEN", **more):
    return {"pool": pool, "token": "T" + pool, "symbol": pool.upper(), "feePctDay": {"1h": h1, "24h": h24}, "tvlUsd": tvl, "verdict": {"level": level}, **more}


class Alerts(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.data = Path(tmp.name)

    def names(self, *rows, **cfg):
        return [h["pool"] for h in pa.hits(list(rows), pa.clean(cfg))]

    def test_both_hours_the_size_and_the_check_must_pass(self):
        self.assertEqual(self.names(row()), ["p1"])
        for bad in (row(h1=9), row(h24=9), row(tvl=4999), row(level="WAIT"), row(level="SKIP"), row(clone=True), row(h1=None), row(tvl=None),
                    row(h24=float("nan")), {"pool": "x"}, {**row(), "pool": None}):
            self.assertEqual(self.names(bad), [], bad)
        self.assertEqual(self.names(row(level="WAIT"), requireGates=False), ["p1"])
        self.assertEqual(self.names(row(h24=None, feePace24h=12)), ["p1"])
        self.assertEqual(self.names(row("a", h24=12), row("b", h24=40, token="Ta"), row("c", h24=30)), ["b", "c"])      # one per token

    def test_told_once_and_again_only_when_it_grew_a_lot(self):
        told = [len(pa.check(self.data, "solana", [row(h24=fee)], now=t)) for fee, t in
                ((20, 1000), (20, 1060), (31, 1120), (29, 9000), (31, 9060), (40, 20000))]
        self.assertEqual(told, [1, 0, 0, 0, 1, 0])
        self.assertEqual([x["again"] for x in pa.view(self.data)["items"]], [True, False])
        self.assertEqual(len(pa.check(self.data, "bnb", [row(h24=20)], now=9100)), 1)                                    # another chain, another token
        self.assertEqual(len(pa.check(self.data, "solana", [row(h24=20)], now=20000 + 8 * 86400)), 1)                    # away for a week

    def test_settings_are_the_owners_and_bad_ones_change_nothing(self):
        got = pa.configure(self.data, {"minFeePctDay": "25", "chains": ["bnb", "nope"], "phone": False, "x": 1})["config"]
        self.assertEqual((got["minFeePctDay"], got["chains"], got["phone"], got["enabled"]), (25.0, ["bnb"], False, True))
        for bad in ({"minFeePctDay": "abc"}, {"minFeePctDay": 0}, {"againX": 1}, {"minTvlUsd": -1}, {"minTvlUsd": "nan"}):
            with self.assertRaises(ValueError):
                pa.configure(self.data, bad)
        self.assertEqual(pa.view(self.data)["config"], got)
        self.assertEqual(pa.check(self.data, "solana", [row(h1=90, h24=90)]), [])
        pa.configure(self.data, {"enabled": False})
        self.assertEqual(pa.check(self.data, "bnb", [row(h1=90, h24=90)]), [])

    def test_a_broken_file_starts_over(self):
        for text in ("", "[]", "{", '{"config": 3}', '{"config": {"minFeePctDay": "x"}}'):
            (self.data / "pool_alerts.json").write_text(text)
            self.assertEqual(pa.view(self.data)["config"], pa.clean({}))

    def sent(self, chain, rows, ping=()):
        out = []
        with patch.object(notify, "send", side_effect=out.append), patch.object(pa.threading, "Thread", side_effect=lambda target, args, **_: type("T", (), {"start": lambda s: target(*args)})()):
            pa.saw(self.data, chain, {"rows": rows, "ping": {"rows": [{"pool": p} for p in ping]}})
        return out

    def test_one_message_per_scan_and_none_that_ping_sent(self):
        out = self.sent("solana", [row(f"p{i}", h24=20 + i) for i in range(10)])
        self.assertEqual(len(out), 1)
        self.assertIn("dan 2 lagi", out[0])
        self.assertFalse(notify.urgent(out[0]))
        self.assertEqual(self.sent("rh", [row("a")], ping=["a"]), [])
        self.assertEqual(pa.view(self.data)["items"][0]["chain"], "rh")                                                  # still in the app
        self.assertEqual(len(self.sent("rh", [row("b")], ping=["a"])), 1)
        self.assertEqual(len(self.sent("bnb", [row("a")], ping=["a"])), 1)
        pa.configure(self.data, {"phone": False})
        self.assertEqual(self.sent("bnb", [row("z")]), [])

    def test_a_failure_never_reaches_the_scan(self):
        with patch.object(pa, "check", side_effect=OSError("disk")), patch.object(backlog, "error") as noted:
            pa.saw(self.data, "solana", {"rows": [row()]})
        noted.assert_called_once()

    def test_every_live_scan_is_looked_at(self):
        with patch.object(web, "DATA", self.data), patch.object(web, "_POOL_CACHE", {}), patch.object(web, "init_runtime"), \
                patch.object(web, "_fetch_pools_live", return_value={"t": 1, "rows": [row()]}), patch.object(notify, "send"):
            web.get_pools("bnb", force=True)
        self.assertEqual(json.loads((self.data / "pool_alerts.json").read_text())["items"][0]["pool"], "p1")


if __name__ == "__main__":
    unittest.main()

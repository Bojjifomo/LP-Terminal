import tempfile
import unittest
from pathlib import Path
from unittest import mock

from lp_terminal import web
from lp_terminal.core import execution, problems


class ProblemsTest(unittest.TestCase):
    def setUp(self):
        problems.clear()
        self.addCleanup(problems.clear)

    def test_keeps_cause_and_place_without_secrets(self):
        sig = "5" * 88
        try:
            raise RuntimeError(f"429 from https://rpc.example.com/v2/SECRETPATH?api-key=SECRETKEY token=SECRETTOKEN wallet {sig}")
        except RuntimeError as exc:
            problems.record("trade open", exc, chain="solana")
        row = problems.recent()[0]
        self.assertIn("RuntimeError: 429 from https://rpc.example.com", row["message"])
        self.assertIn("test_problems.py:", row["where"])
        for secret in ("SECRET", sig):
            self.assertNotIn(secret, str(row))
        self.assertNotIn("12, 34", problems.scrub("key " + str([12, 34] * 32)))

    def test_repeats_are_counted_and_capped(self):
        for i in range(5):
            problems.record("auto rules", f"timeout after {i}s", chain="bnb")
        self.assertEqual([r["count"] for r in problems.recent()], [5])
        for i in range(100):
            problems.record(f"source {chr(65 + i % 26)}{chr(65 + i // 26)}", "x")
        self.assertEqual(len(problems.recent()), problems.KEEP)

    def test_yesterday_is_gone(self):
        with mock.patch.object(problems.time, "time", return_value=problems.time.time() - 2 * 86400):
            problems.record("old", "x")
        self.assertEqual(problems.recent(), [])

    def test_recording_never_raises(self):
        class Bad:
            def __str__(self):
                raise RuntimeError("no text")
        problems.record("x", Bad())

    def test_executor_without_answer_is_named(self):
        self.assertEqual(execution.final_result("not json", 1)["stage"], "output")
        self.assertEqual(execution.unknown("timeout")["status"], "confirmation_unknown")
        self.assertEqual([(r["message"], r.get("exit")) for r in problems.recent()],
                         [("Killed: no answer before the time limit", None), ("No usable result", "1")])

    def test_live_failure_keeps_result_and_adds_cause(self):
        def boom(*_a, **_k):
            raise ConnectionError("RPC closed the connection")
        with tempfile.TemporaryDirectory() as d, mock.patch.object(web, "DATA", Path(d)), \
                mock.patch.object(web, "init_runtime"), mock.patch.object(web, "practice_mode", return_value=False), \
                mock.patch.object(web, "_arena_before_trade", return_value=[]), mock.patch.object(web, "_arena_after_trade"), \
                mock.patch.object(web.notify, "critical"), mock.patch.object(web.preflight, "observe"), \
                mock.patch.object(web.engines, "execute_solana", side_effect=boom), \
                mock.patch.object(web, "_close_snapshot", return_value={}):
            res = web.run_trade_action("solana", "close", {"id": "p1"})
        self.assertEqual((res["ok"], res["status"], res["requiresAttention"], res["error"]),
                         (False, "confirmation_unknown", True, execution.unknown()["error"]))
        rows = problems.recent()
        self.assertIn("ConnectionError: RPC closed the connection", [r["message"] for r in rows])
        self.assertIn("trade close result", [r["source"] for r in rows])


if __name__ == "__main__":
    unittest.main()

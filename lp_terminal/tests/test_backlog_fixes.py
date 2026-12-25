"""Faults found in the backlog of 2026-12-25: shared temp files, skipped auto checks, unclear partial re-entry."""
import json
import threading
import time
import unittest
from unittest.mock import patch

from lp_terminal import web
from lp_terminal.core import backlog, execution, feed
from lp_terminal.tests.test_arena_web import Base

HALF = {"ok": False, "reopenSol": 11.907, "sent": True, "requiresAttention": True, "status": "partial", "error": "re-opened 1 slice(s) only", "opened": {"ok": False, "results": [
    {"slice": 1, "sol": 1.9845, "ok": True, "signature": "a"}, {"slice": 2, "sol": 3.969, "ok": False, "partial": True, "signature": "b"}]}}


class Files(Base):
    def test_parallel_saves_never_fail_or_leave_litter(self):
        path, errors = self.dir / "ink" / "pf_cache.json", []

        def work(n):
            try:
                for i in range(60):
                    web._jsave(path, {"n": n, "i": i, "pad": "x" * 5000})
            except Exception as exc:
                errors.append(exc)
        threads = [threading.Thread(target=work, args=(n,)) for n in range(8)]
        [t.start() for t in threads]
        [t.join() for t in threads]
        self.assertEqual(errors, [])
        self.assertIn("pad", json.loads(path.read_text()))
        self.assertEqual([p.name for p in path.parent.iterdir()], ["pf_cache.json"])

    def test_unwritable_cache_does_not_stop_the_auto_check(self):
        with patch.object(web, "_fetch_portfolio_live", return_value={"t": 1, "rows": []}), \
                patch.object(web, "_jsave", side_effect=OSError("disk full")), patch.object(backlog, "error") as heard:
            self.assertEqual(web.get_portfolio("ink", "0xw", force=True)["rows"], [])
        heard.assert_called_once()

    def test_running_action_survives_a_portfolio_read(self):
        feed.init(self.dir)
        aid = feed.start("solana", "reenter", "x")
        feed.step(aid, "langkah")
        feed.init(self.dir)
        item = feed.recent()["items"][0]
        self.assertEqual((item["status"], len(item["steps"])), ("running", 1))


class Reentry(Base):
    def test_says_how_much_sol_is_not_back_in_the_pool(self):
        self.portfolio("solana")
        with patch.object(web.notify, "send") as sent:
            r = self.live("solana", "reenter", {**HALF})
        for part in ("Dari 11.91 SOL", "kebuka lagi 1.98 SOL", "3.97 SOL masih dicek", "5.95 SOL belum dikirim"):
            self.assertIn(part, r["error"])
        self.assertTrue(r["requiresAttention"])
        sent.assert_called_once()

    def test_notification_failure_changes_nothing(self):
        self.portfolio("solana")
        with patch.object(web.notify, "send", side_effect=RuntimeError):
            self.assertIn("11.91", self.live("solana", "reenter", {**HALF})["error"])

    def test_silent_when_amounts_are_missing_or_complete(self):
        for raw in (None, {}, {"ok": True, "reopenSol": 5}, {"reopenSol": "x"}, {"reopenSol": 2, "opened": {"results": [{"ok": True}]}}, {"reopenSol": 1, "opened": {"results": "bad"}}):
            self.assertEqual(web._reopen_gap(raw), "")


def sent(n, slice_, total=3, **more):
    return {"hash": str(n) * 88, "stage": "open", "confirmed": False, "slice": slice_, "slices": total, "endOfSlice": True,
            "lastValidBlockHeight": 100, "finalOpen": slice_ == total, **more}


def landed(n):
    return {"hash": str(n) * 88, "stage": "open", "confirmed": True}


def gone(n, **more):
    return {"hash": str(n) * 88, "stage": "open", "confirmed": False, "outcome": "expired", **more}


WHOLE = [sent(1, 1), landed(1), sent(2, 2), gone(2), sent(3, 2), landed(3), sent(4, 3), landed(4)]


class Resent(Base):
    def record(self, log, ok=True, chain="solana", status=None):
        def execute():
            with open(execution.child_env({})["LP_EXEC_TRACE"], "a") as f:
                f.writelines(json.dumps(e) + "\n" for e in log)
            return {"ok": ok, **({"status": status, "sent": True, "requiresAttention": True} if status else {})}
        result = execution.guarded(self.dir, chain, "open", {"id": str(len(log)), "n": time.time_ns()}, execute)
        return result, json.loads((self.dir / chain / "execution.json").read_text())

    def test_complete_ladder_after_a_resend_is_a_success(self):
        result, saved = self.record(WHOLE)
        self.assertTrue(result["ok"])
        self.assertFalse(result.get("requiresAttention"))
        self.assertEqual((saved["status"], saved["requiresAttention"], saved["ladder"]), ("done", False, {"completed": 3, "total": 3}))
        self.assertIn("2" * 88, saved["hashes"])

    def test_anything_less_stays_uncertain(self):
        cases = {
            "no evidence": [e for e in WHOLE if "outcome" not in e],
            "slice never resent": [sent(1, 1), landed(1), sent(2, 2), gone(2)],
            "resend unconfirmed": WHOLE[:5],
            "last slice missing": WHOLE[:6],
            "drop also confirmed": WHOLE + [landed(2)],
            "other stage": [{**e, "stage": "swap"} if "outcome" in e else e for e in WHOLE],
            "no expiry height": [{k: v for k, v in e.items() if k != "lastValidBlockHeight"} for e in WHOLE],
            "unknown signature": WHOLE + [gone(9)] + [sent(8, 3)],
        }
        for name, log in cases.items():
            with self.subTest(name):
                result, saved = self.record(log)
                self.assertFalse(result["ok"])
                self.assertTrue(saved["requiresAttention"])
        self.assertFalse(self.record(WHOLE, chain="ink")[0]["ok"])

    def test_stopped_after_a_drop(self):
        result, saved = self.record(WHOLE[:4], ok=False, status="partial")
        self.assertEqual((result["status"], saved["ladder"]), ("partial", {"completed": 1, "total": 3}))
        result, saved = self.record([sent(1, 1), gone(1)], ok=False, status="expired")
        self.assertEqual((result["ok"], saved["status"], saved["requiresAttention"]), (False, "expired", True))


if __name__ == "__main__":
    unittest.main()

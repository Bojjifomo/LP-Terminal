"""Backlog: it keeps the cause of a failure, never a secret, never yesterday, and never touches a trade."""
import json
import os
import threading
import time
import unittest
import urllib.error
import urllib.request
from http.server import ThreadingHTTPServer
from unittest.mock import patch

from lp_terminal import web
from lp_terminal.adapters.base import run_node
from lp_terminal.core import backlog
from lp_terminal.core.execution import child_env
from lp_terminal.tests.test_arena_web import ACTIONS, CHAINS, ENGINE, Base as ArenaBase

HASH = "0x" + "ab" * 32


class Base(ArenaBase):
    def setUp(self):
        super().setUp()
        backlog.bind(self.dir)
        backlog._client.clear()

    def file(self):
        return self.dir / f"backlog-{backlog.today()}.json"

    def op(self):
        return backlog._data["ops"][-1]


class Cause(Base):
    def test_swallowed_exception_reaches_the_report(self):
        for chain in CHAINS:
            with self.subTest(chain=chain), patch.object(web, "practice_mode", return_value=False), \
                    patch.object(web.preflight, "gate", return_value=None), \
                    patch.object(web.engines, ENGINE[chain], side_effect=KeyError("sqrtPriceX96")):
                res = web.run_trade_action(chain, "open", {"pool": "0xp", "symbol": "ABC", "usd": 50})
                self.assertEqual(res["status"], "confirmation_unknown")
                self.assertNotIn("sqrtPriceX96", json.dumps(res))
                text = backlog.report(self.op()["id"])
                self.assertIn("KeyError: 'sqrtPriceX96'", text)
                self.assertEqual(len(self.op()["exceptions"]), 1)
                self.assertIn(res["operationId"], text)

    def test_executor_output_steps_and_transaction_trace(self):
        script = self.dir / "fake.mjs"
        script.write_text(f"""
            import {{ appendFileSync }} from "node:fs";
            process.stderr.write('@@P {{"msg":"kirim close","hash":"{HASH}","ok":true}}\\n');
            appendFileSync(process.env.LP_EXEC_TRACE, JSON.stringify({{hash:"{HASH}",stage:"close",confirmed:true}}) + "\\n");
            await new Promise(r => setTimeout(r, 700));
            console.error("Error: Bin crossed at 8388607");
            process.exit(1);""")

        def engine(action, params, wallet, cfg, on_step=None):
            return run_node(["node", str(script)], self.dir, on_step=on_step)
        with patch.object(web, "practice_mode", return_value=False), patch.object(web.preflight, "gate", return_value=None), \
                patch.object(web.engines, "execute_bnb", engine):
            web.run_trade_action("bnb", "reenter", {"id": "g1", "pool": "0xp", "symbol": "ABC"})
        op = self.op()
        self.assertEqual([s["msg"] for s in op["steps"]], ["kirim close", "Error: Bin crossed at 8388607"])
        self.assertEqual(op["steps"][0]["hash"], HASH)
        self.assertEqual(op["trace"], [{"hash": HASH, "stage": "close", "confirmed": True}])
        self.assertEqual((op["runs"][0]["script"], op["runs"][0]["exit"]), ("fake.mjs", 1))
        self.assertEqual(backlog.slowest(op)["after"], "kirim close")
        text = backlog.report()
        self.assertIn("Bin crossed at 8388607", text)
        self.assertIn('setelah "kirim close"', text)
        steps = web.feed.recent()["items"][0]["steps"]
        self.assertEqual((steps[0]["msg"], steps[0]["hash"]), ("kirim close", HASH))

    def test_timeout_is_named(self):
        script = self.dir / "slow.mjs"
        script.write_text("console.error('nunggu konfirmasi'); await new Promise(r => setTimeout(r, 20000));")
        handle = backlog.begin(self.dir, "rh", "close", {}, False)
        res = run_node(["node", str(script)], self.dir, timeout=1)
        backlog.end(handle, res)
        self.assertTrue(self.op()["runs"][0]["timeout"])
        self.assertIn("WAKTU HABIS", backlog.report())

    def test_background_errors_are_counted_not_repeated(self):
        for i in range(50):
            backlog.error("scan pool", "bnb", TimeoutError(f"read timed out after {i}"))
        rows = backlog.view()["errors"]
        self.assertEqual([r["count"] for r in rows], [50])
        self.assertEqual(backlog.view()["problems"], 0)
        backlog.error("scan pool", "rh", TimeoutError("read timed out after 1"))
        self.assertEqual(len(backlog.view()["errors"]), 2)

    def test_refusal_is_not_an_error(self):
        self.live("rh", "open", web.preflight.rejected("rpc_429"))
        self.assertEqual(self.op()["status"], "refused")
        self.assertEqual(backlog.view()["problems"], 0)


class Isolation(Base):
    def test_a_broken_backlog_never_changes_a_trade(self):
        want = {"ok": True, "hash": HASH, "positions": ["1"]}
        boom = RuntimeError("disk")
        for breaks in ("_roll", "_save", "scrub", "_clean", "today"):
            for chain in CHAINS:
                for action in ACTIONS:
                    with self.subTest(breaks=breaks, chain=chain, action=action), patch.object(backlog, breaks, side_effect=boom):
                        res = self.live(chain, action, dict(want), operationId=f"{breaks}{action}")
                        self.assertTrue(res["ok"], res)
                        self.assertEqual(res["hash"], HASH)
                    self.assertIsNone(backlog.current())

    def test_result_is_passed_through_untouched(self):
        with patch.object(backlog, "begin", return_value=None):
            plain = self.live("rh", "close", {"ok": True, "hash": HASH}, operationId="a")
        heard = self.live("rh", "close", {"ok": True, "hash": HASH}, operationId="b")
        for r in (plain, heard):
            r.pop("operationId")
        self.assertEqual(plain, heard)

    def test_trace_env_still_belongs_to_the_interlock(self):
        seen = []

        def engine(*a, **k):
            seen.append(child_env({})["LP_EXEC_TRACE"])
            return {"ok": True, "hash": HASH}
        with patch.object(web, "practice_mode", return_value=False), patch.object(web.engines, "execute_rh", engine):
            web.run_trade_action("rh", "close", {"id": "g1", "pool": "0xp"})
        self.assertEqual(seen, [str((self.dir / "rh" / "execution-events.jsonl").resolve())])


class Secrets(Base):
    def test_nothing_secret_is_stored(self):
        env = {"RH_PRIVATE_KEY": "0x" + "5e" * 32, "DLMM_PRIVATE_KEY": "4kQz" + "Rt7W" * 21, "LP_WEB_PIN": "4821", "ALCHEMY_API_KEY": "alch_Zx81kkQp",
               "SOLANA_RPC_URL": "https://mainnet.helius-rpc.com/?api-key=11112222-aaaa"}
        leak = (f"fail {env['RH_PRIVATE_KEY']} {'5e' * 32} {env['DLMM_PRIVATE_KEY']} pin 4821 {env['SOLANA_RPC_URL']} "
                "https://eth-mainnet.g.alchemy.com/v2/OtherKey999 wss://user:pw77@node.example/ws/Path55 "
                f"[{','.join(['17'] * 64)}] Authorization: Bearer eyJhbGciOi.J9 apiKey=qwerty123")
        with patch.dict(os.environ, env):
            with patch.object(web, "practice_mode", return_value=False), patch.object(web.engines, "execute_rh", side_effect=RuntimeError(leak)):
                web.run_trade_action("rh", "close", {"id": "g1", "pool": "0xp", "symbol": leak, "pin": "4821", "wallet": "0xWallet"})
            backlog.error("x", "rh", RuntimeError(leak))
            backlog.client("rh", {"message": leak, "detail": leak, "crumbs": [leak]})
            backlog.note("rh", leak)
            stored = self.file().read_text() + backlog.report() + json.dumps(backlog.view())
        for secret in ("5e5e5e", "Rt7W", "Zx81", "11112222", "OtherKey999", "pw77", "Path55", "17,17", "eyJ", "qwerty"):
            self.assertNotIn(secret, stored)
        # On its own: a clock or an id may hold the same four digits (…176.364821).
        self.assertNotRegex(stored, r"(?<![\w.])4821(?!\w)")
        self.assertIn("mainnet.helius-rpc.com", stored)
        self.assertEqual(self.file().stat().st_mode & 0o777, 0o600)

    def test_hashes_survive(self):
        with patch.dict(os.environ, {"LP_WEB_PIN": "abab"}):
            self.assertEqual(backlog.scrub(HASH), HASH)


class Daily(Base):
    def test_yesterday_is_deleted_and_nothing_else(self):
        keep = ["journal.jsonl", "auto_rules.json", "activity_log.jsonl", "backlog-notes.json", "rh/execution.json"]
        for name in keep:
            (self.dir / name).parent.mkdir(exist_ok=True)
            (self.dir / name).write_text("{}")
        backlog.error("a", None, RuntimeError("hari ini"))
        first = self.file()
        self.assertTrue(first.is_file())
        running = backlog.begin(self.dir, "rh", "close", {"symbol": "ABC"}, False)
        with patch.object(backlog, "today", return_value="2099-01-01"):
            backlog.tick()
            self.assertFalse(first.exists())
            self.assertEqual(backlog.view()["errors"], [])
            backlog.end(running, {"ok": True})
            self.assertEqual([o["status"] for o in backlog.view()["ops"]], ["done"])
            self.assertTrue((self.dir / "backlog-2099-01-01.json").is_file())
        for name in keep:
            self.assertTrue((self.dir / name).is_file(), name)

    def test_restart_keeps_today_and_flags_the_cut_off_action(self):
        backlog.error("a", None, RuntimeError("x"))
        handle = backlog.begin(self.dir, "solana", "reenter", {"symbol": "ABC"}, False)
        backlog.step(handle[0], "swap dikirim")
        backlog.tick()
        backlog._op.reset(handle[1])
        backlog.bind(self.dir / "other")
        backlog.bind(self.dir)
        v = backlog.view()
        self.assertEqual((len(v["errors"]), v["ops"][0]["status"]), (1, "failed"))
        self.assertIn("restart", v["ops"][0]["error"])
        self.assertIn("swap dikirim", backlog.report())

    def test_broken_file_starts_clean(self):
        self.file().write_text('{"ops": 3')
        backlog.bind(self.dir / "other")
        backlog.bind(self.dir)
        self.assertEqual(backlog.view()["ops"], [])

    def test_size_stays_bounded_and_failures_outlive_successes(self):
        for i in range(backlog.MAX_OPS + 20):
            h = backlog.begin(self.dir, "rh", "close", {"symbol": f"C{i}"}, False)
            for n in range(200 if i < 3 else 1):
                backlog.step(h[0], f"langkah {n} " + "x" * 300)
            backlog.end(h, {"ok": i >= 3})
        ops = backlog.view()["ops"]
        self.assertEqual(len(ops), backlog.MAX_OPS)
        self.assertEqual(sum(o["status"] == "failed" for o in ops), 3)
        self.assertLessEqual(len(backlog._data["ops"][0]["steps"]), backlog.MAX_STEPS)
        self.assertLess(len(backlog.report()), backlog.REPORT_LIMIT + 1000)


class Http(Base):
    def setUp(self):
        super().setUp()
        self.srv = ThreadingHTTPServer(("127.0.0.1", 0), web.Handler)
        threading.Thread(target=self.srv.serve_forever, daemon=True).start()
        self.addCleanup(self.srv.server_close)
        self.addCleanup(self.srv.shutdown)

    def call(self, path, body=None, **headers):
        req = urllib.request.Request(f"http://127.0.0.1:{self.srv.server_port}{path}", data=None if body is None else json.dumps(body).encode(), headers=headers)
        try:
            with urllib.request.urlopen(req, timeout=5) as r:
                return r.status, json.loads(r.read())
        except urllib.error.HTTPError as e:
            return e.code, json.loads(e.read())

    def test_note_client_report_clear(self):
        self.assertEqual(self.call("/api/backlog/note?chain=rh", {"text": "close macet", "crumbs": ["klik Close"]})[0], 200)
        self.assertEqual(self.call("/api/backlog/note", {"text": "  "})[0], 400)
        self.assertTrue(self.call("/api/backlog/client?chain=rh", {"message": "x is not a function"})[1]["ok"])
        code, rep = self.call("/api/backlog/report")
        for part in ("close macet", "klik Close", "x is not a function"):
            self.assertIn(part, rep["text"])
        self.assertEqual(self.call("/api/backlog/report?id=nope")[0], 404)
        self.assertEqual(self.call("/api/backlog/clear", {}, Origin="http://evil.example")[0], 403)
        self.assertEqual(self.call("/api/backlog")[1]["problems"], 1)
        self.assertEqual(self.call("/api/backlog/clear", {})[1]["problems"], 0)

    def test_server_error_is_recorded_with_its_route(self):
        with patch.object(web, "get_overview", side_effect=RuntimeError("meledak")), patch.object(web.traceback, "print_exc"):
            code, _ = self.call("/api/overview")
        self.assertEqual(code, 502)
        row = self.call("/api/backlog")[1]["errors"][0]
        self.assertTrue(row["source"].startswith("GET /api/"))
        self.assertIn("meledak", row["msg"])

    def test_browser_cannot_flood(self):
        self.assertEqual(sum(backlog.client("rh", {"message": f"e{time.time()}"}) for _ in range(100)), 30)


if __name__ == "__main__":
    unittest.main()

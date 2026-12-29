"""The one Node runner, and the Robinhood, Elysium and Solana engines in their new place. No network, no wallet."""
import json
import os
import re
import shutil
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import patch

from lp_terminal import engines
from lp_terminal.adapters import elysium, rh, solana
from lp_terminal.adapters.elysium import node as ely_node
from lp_terminal.adapters.rh import node
from lp_terminal.adapters.solana import node as sol_node, settings as sol_settings
from lp_terminal.core import node_runner, preflight

ROOT = Path(__file__).resolve().parents[2]


@unittest.skipUnless(shutil.which("node"), "Node missing")
class Runner(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)

    def go(self, code, timeout=20, on_step=None):
        f = Path(self.tmp.name) / "x.mjs"
        f.write_text(code)
        return node_runner.run(["node", str(f)], dict(os.environ), timeout=timeout, on_step=on_step)

    def test_steps_and_answer(self):
        seen = []
        res = self.go("console.error('@@P '+JSON.stringify({msg:'sent',hash:'0x1',ok:true}));console.error('plain');"
                      "console.log(JSON.stringify({ok:true,hash:'0x1'}))",
                      on_step=lambda m, **k: seen.append((m, k.get("hash_"))))
        self.assertTrue(res["ok"])
        self.assertEqual(seen, [("sent", "0x1"), ("plain", None)])

    def test_no_answer_is_unknown_and_nothing_stays_running(self):
        pid = Path(self.tmp.name) / "pid"
        res = self.go("import {spawn} from 'node:child_process';import {writeFileSync} from 'node:fs';"
                      f"const c=spawn('sleep',['60']);writeFileSync({json.dumps(str(pid))},String(c.pid));setInterval(()=>{{}},1000)",
                      timeout=3)
        self.assertEqual((res["ok"], res["sent"], res["retryable"]), (False, True, False))
        child = int(pid.read_text())
        for _ in range(50):
            stat = Path(f"/proc/{child}/stat")
            if not Path("/proc").is_dir() or not stat.exists() or stat.read_text().rsplit(")", 1)[1].split()[0] == "Z":
                break
            time.sleep(0.1)
        else:
            self.fail("the child is still running")

    def test_garbage_is_unknown(self):
        self.assertTrue(self.go("console.log('hello')")["requiresAttention"])


class Record(unittest.TestCase):
    def test_a_failure_while_counting_never_reaches_the_trade(self):
        def broken():
            raise RuntimeError("no links")
        with tempfile.TemporaryDirectory() as d:
            log = Path(d) / "u.jsonl"
            node_runner.record(log, ROOT / "rpc_monitor" / "meter.py", "x", broken, "swap.mjs", ["--dry-run"],
                               {"ok": True, "rpc": {"byHost": {"public": 2}}})
            self.assertEqual(json.loads(log.read_text())["mode"], "dry-run")


class ElysiumHome(unittest.TestCase):
    def test_saved_data_stays_in_the_old_folder(self):
        self.assertEqual(elysium.DATA, ROOT / "elysium_terminal" / "data")
        self.assertEqual(ely_node.USAGE_LOG, elysium.DATA / "rpc_usage.jsonl")

    def test_every_executor_script_is_there(self):
        for f in ("lib", "wallet", "open_ladder", "close", "reenter", "swap", "cleanup", "tight"):
            self.assertTrue((ely_node.EXECUTOR / f"{f}.mjs").is_file(), f)

    def test_only_steps_reach_the_activity_and_the_robinhood_key_stays_out(self):
        got = []
        def fake(cmd, env, on_step=None, plain=True, **k):
            on_step("sent", hash_="0x1", ok=True)
            self.assertFalse(plain)
            self.assertNotIn("RH_PRIVATE_KEY", env)
            return {"ok": True}
        with patch.object(ely_node, "ready", return_value=None), patch.object(ely_node.node_runner, "run", fake), \
                patch.dict(os.environ, {"RH_PRIVATE_KEY": "fixture"}):
            ely_node.run("swap.mjs", [], on_progress=got.append)
        self.assertEqual(got, [{"msg": "sent", "hash": "0x1", "ok": True}])

    def test_the_sale_after_a_close_waits_for_the_token(self):
        self.assertIn("if (b >= tokOut) break;", (ely_node.EXECUTOR / "reenter.mjs").read_text())


class SolanaHome(unittest.TestCase):
    def test_saved_data_stays_in_the_old_folder(self):
        data = ROOT / "dlmm_terminal" / "data"
        self.assertEqual((solana.DATA, sol_node.USAGE_LOG, sol_settings.PATH),
                         (data, data / "rpc_usage.jsonl", data / "settings.json"))
        self.assertIn('new URL("../../../dlmm_terminal/data/", import.meta.url)', (sol_node.EXECUTOR / "swap.mjs").read_text())

    def test_every_executor_script_is_there(self):
        for f in ("wallet", "open_ladder", "close_position", "claim_fee", "reenter", "flip_bidask", "sell", "cleanup"):
            self.assertTrue((sol_node.EXECUTOR / f"{f}.mjs").is_file(), f)

    def test_the_old_install_of_the_sdk_still_counts(self):
        with tempfile.TemporaryDirectory() as d:
            new, old = Path(d) / "new", Path(d) / "old"
            (old / "@meteora-ag" / "dlmm").mkdir(parents=True)
            with patch.object(sol_node.shutil, "which", return_value="node"):
                with patch.object(sol_node, "MODULES", (new, old)):
                    self.assertIsNone(sol_node.ready())
                    self.assertEqual(sol_node.environment()["NODE_PATH"], str(old))
                    with patch.object(engines, "_offline", return_value=False), patch.object(engines, "_sync_solana_env"), \
                            patch.object(preflight.subprocess, "run") as probe:
                        probe.return_value.stdout = "{}"
                        preflight.probe("solana", "11111111111111111111111111111111")
                    self.assertEqual(probe.call_args.kwargs["env"]["NODE_PATH"], str(old))
                with patch.object(sol_node, "MODULES", (new,)):
                    self.assertIn("npm install", sol_node.ready())


class RobinhoodHome(unittest.TestCase):
    def test_saved_data_stays_in_the_old_folder(self):
        self.assertEqual(rh.DATA, ROOT / "rh_terminal" / "data")
        self.assertEqual(node.USAGE_LOG, ROOT / "rh_terminal" / "data" / "rpc_usage.jsonl")

    def test_every_executor_script_is_there(self):
        for f in ("lib", "wallet", "open_ladder", "close", "reenter", "swap", "cleanup"):
            self.assertTrue((node.EXECUTOR / f"{f}.mjs").is_file(), f)

    def test_the_old_install_of_ethers_still_counts(self):
        with tempfile.TemporaryDirectory() as d:
            new, old = Path(d) / "new", Path(d) / "old"
            (old / "ethers").mkdir(parents=True)
            with patch.object(node, "MODULES", (new, old)), patch.object(node.shutil, "which", return_value="node"):
                self.assertIsNone(node.ready())
                with patch.object(node.node_runner, "run", return_value={"ok": True}) as run:
                    node.run("wallet.mjs", [])
                self.assertEqual(run.call_args.args[1]["NODE_PATH"], str(old))
            with patch.object(node, "MODULES", (new,)), patch.object(node.shutil, "which", return_value="node"):
                self.assertIn("npm install", node.ready())

    def test_the_app_does_not_lean_on_the_old_pages(self):
        for f in (ROOT / "lp_terminal").rglob("*.py"):
            if "tests" not in f.parts:
                self.assertIsNone(re.search(r"^\s*(from|import) (rh|elysium|dlmm)_terminal", f.read_text(), re.M), f)


if __name__ == "__main__":
    unittest.main()

"""All signers and action dispatches are replaced. No chain or wallet access."""
import json
import tempfile
import threading
import unittest
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from unittest.mock import Mock, patch

from lp_terminal import web
from lp_terminal.core import auto, execution as ex


class Safety(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.rule = auto.Store(self.root)
        self.rule.set_rule("a", {"tp": 1}, {}, 1)
        self.rows = [{"id":"a","pnlPct":10,"state":"in"}]
        self.params = {"id":"a"}
        self.action = Mock(return_value={"ok":True})
        for key, value in [("DATA",self.root), ("_dispatch",self.action),
                           ("practice_mode",lambda:False), ("init_runtime",lambda:None)]:
            p = patch.object(web,key,value)
            p.start()
            self.addCleanup(p.stop)

    def run_trade(self,*args):
        return web.run_trade_action("bnb","close",self.params)

    def tick(self,fn):
        return auto.run_once(self.rule,self.rows,False,100000,fn)

    def test_concurrent_jobs(self):
        started, release = threading.Event(), threading.Event()
        def execute(*args):
            started.set()
            release.wait(3)
            return {"ok":True}
        self.action.side_effect=execute
        with ThreadPoolExecutor(2) as pool:
            running=pool.submit(self.run_trade)
            self.assertTrue(started.wait(2))
            try:
                self.assertTrue(self.run_trade()["locked"])
                self.assertTrue(web.run_trade_action("bnb","swap",{"id":"b"})["locked"])
                self.assertFalse(self.tick(self.run_trade)[0]["ok"])
                self.assertEqual(self.rule.view()["rules"]["a"]["status"], "armed")
            finally:
                release.set()
            self.assertTrue(running.result()["ok"])
        self.assertEqual(self.action.call_count,1)

    def test_tick_overlap(self):
        def execute(*args):
            self.assertEqual(self.tick(self.action),[])
            return {"ok":True}
        self.assertTrue(self.tick(execute)[0]["ok"])
        self.action.assert_not_called()

    def test_replay(self):
        self.assertTrue(self.run_trade()["ok"])
        self.assertTrue(self.run_trade()["locked"])
        self.assertEqual(self.action.call_count,1)

    def test_restart(self):
        path=self.root/"bnb"
        path.mkdir()
        ex.write(path/"execution.json",{"status":"running","operationId":"stale1"})
        self.assertTrue(self.run_trade()["ok"])
        self.action.assert_called_once()

    def test_timeout(self):
        self.action.side_effect=[TimeoutError(), {"ok":True}]
        self.assertEqual(self.run_trade()["status"],"confirmation_unknown")
        self.assertTrue(self.run_trade()["ok"])

    def test_auto_exception(self):
        self.tick(Mock(side_effect=TimeoutError()))
        self.assertEqual(self.rule.view()["rules"]["a"]["status"],"attention")

    def test_auto_partial(self):
        self.tick(lambda *_:dict(ok=True,status="partial"))
        self.assertEqual(self.rule.view()["rules"]["a"]["status"],"attention")

    def test_partial_close(self):
        fn=Mock(side_effect=[{"ok":True,"signatures":["confirmed"]},{"ok":False}])
        r=ex.batch(["a","b","c"],fn)
        self.assertEqual((r["completedStages"],fn.call_count),(["a"],2))
        self.assertTrue(r["requiresAttention"])

    def test_partial_reentry_evicts_only_affected_portfolio_and_does_not_lock(self):
        self.action.side_effect=[
            dict(ok=False,status="partial",sent=True,requiresAttention=True,leftover={"unverified":["p"]}),
            dict(ok=True),
        ]
        with patch.object(web,"_PF_CACHE",{"solana:w":{}, "bnb:w":{}}), \
             patch.object(web.preflight,"gate",return_value=None), patch.object(web.notify,"critical"):
            result=web.run_trade_action("solana","reenter",{"id":"a","pool":"mock"})
            self.assertEqual(result["status"],"partial")
            self.assertEqual(web._PF_CACHE,{"bnb:w":{}})
            self.assertTrue(web.run_trade_action("solana","open",{"id":"b","pool":"mock"})["ok"])
            self.assertEqual(self.action.call_count,2)

    def test_claim(self):
        self.action.side_effect=[dict(ok=True,received={"tok":"7"}),dict(ok=False)]
        r=web.run_trade_action("bnb","claim",dict(_convert=True,token="tok"))
        self.assertEqual(r["status"],"partial")
        self.assertEqual(self.action.call_args.args[2]["_raw"],"7")

    def test_claim_missing_proceeds(self):
        self.assertFalse(web.run_trade_action("bnb","claim",dict(_convert=True,token="tok"))["ok"])
        self.assertEqual(self.action.call_count,1)

    def test_practice(self):
        with patch.object(web,"practice_mode",return_value=True):
            self.action.return_value=dict(ok=True,dryRun=True)
            self.assertTrue(self.run_trade()["dryRun"])
            self.assertFalse((self.root/"bnb/execution.json").exists())

    def test_invalid_chain(self):
        self.assertFalse(web.run_trade_action("missing","open",{})["ok"])
        self.action.assert_not_called()

    def test_allowlist(self):
        with patch.dict("os.environ",LP_WEB_ALLOW_LAN="true"):
            self.assertTrue(web.is_allowed_address("192.168.2.1"))
            self.assertFalse(web.is_allowed_address("169.254.0.1"))
            self.assertFalse(web.is_allowed_address("0.0.0.0"))

    def test_invalid_output(self):
        for text in ["", "{}", "[]", '{"ok":1}', '{"ok":true}\n{"ok":', '{"ok":true}\nnoise']:
            self.assertTrue(ex.final_result(text,0)["requiresAttention"])

    def test_exit(self):
        self.assertFalse(ex.final_result('{"ok":true}',1)["ok"])
        self.assertTrue(ex.final_result('noise\n{"ok":true}',0)["ok"])

    def test_partial_fill(self):
        self.assertFalse(ex.final_result('{"ok":true,"left":"1"}',0)["ok"])

    def test_unconfirmed_trace_overrides_success(self):
        def execute(*args):
            path=Path(ex.child_env({})["LP_EXEC_TRACE"])
            path.write_text(json.dumps(dict(hash="0x"+"a"*64,confirmed=False,stage="swap")))
            return {"ok":True}
        self.action.side_effect=execute
        self.assertEqual(self.run_trade()["status"],"confirmation_unknown")


class ResolvedOutcomes(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)

    def invoke(self, chain, outcome, prior=False, mismatch=False):
        def executor():
            sig = "a"*88 if chain == "solana" else "0x"+"a"*64
            other = sig.replace("a","b")
            def event(h, confirmed=False, **fields):
                return json.dumps(dict(hash=h, stage="mint", confirmed=confirmed, **fields))
            log = [event(other), event(other, True)] if prior else []
            log += [event(sig), event(other if mismatch else sig, outcome=outcome, programCode=6002)]
            Path(ex.child_env({})["LP_EXEC_TRACE"]).write_text("\n".join(log))
            return ex.unknown()
        return ex.guarded(self.root, chain, "open", {}, executor)

    def test_definitive_failure_all_chains(self):
        for chain in ("solana", "elysium", "rh", "bnb"):
            with self.subTest(chain=chain):
                r = self.invoke(chain, "reverted")
                self.assertEqual(r["status"], "reverted")
                self.assertTrue(r["sent"])
                self.assertFalse(r["requiresAttention"] or r["retryable"])
                self.assertTrue(ex.guarded(self.root, chain, "open", {}, lambda: {"ok": True})["ok"])

    def test_rpc_refusal_before_broadcast(self):
        r = self.invoke("solana", "rejected")
        self.assertFalse(r["sent"] or r["requiresAttention"])
        self.assertIn("6002",r["error"])

    def test_rejection_after_success_records_partial_without_locking(self):
        r = self.invoke("solana", "rejected", prior=True)
        self.assertEqual(r["status"], "partial")
        self.assertTrue(r["requiresAttention"])
        self.assertTrue(ex.guarded(self.root, "solana", "open", {}, lambda: {"ok": True})["ok"])

    def test_different_hash_never_releases(self):
        self.assertEqual(self.invoke("rh","reverted",mismatch=True)["status"], "confirmation_unknown")

    def test_first_unsent_in_batch(self):
        from lp_terminal.engines import _unsent
        res = ex.batch(["a","b"],lambda _: _unsent("no position"))
        self.assertFalse(res["sent"])
        self.assertTrue(res["retryable"])
        self.assertEqual(res["failedPosition"], "a")

    def test_launch_failure_no_review(self):
        from lp_terminal.adapters.base import run_node
        from lp_terminal.adapters.solana import node as sol
        from lp_terminal.adapters.elysium import node as ely
        from lp_terminal.adapters.rh import node as rh
        with patch("subprocess.Popen",side_effect=OSError):
            results=[run_node(["node"],self.root)]
            for node in (sol,ely,rh):
                with patch.object(node,"ready",return_value=None):
                    results.append(node.run("fixture.mjs",[]))
        for result in results:
            self.assertFalse(result["sent"])
            self.assertTrue(result["retryable"])

    def test_rh_reentry_pins_pool_without_reloading_portfolio(self):
        from lp_terminal import engines
        from lp_terminal.adapters.rh import node
        cfg = dict(position={"rangeTopPct":0,"rangeBottomPct":60}, trade={"maxLossPct":5})
        eng = Mock()
        with patch.object(engines,"ensure_rh",return_value=eng), patch.object(engines,"_sync_practice_env"), \
                patch.object(engines,"practice_mode",return_value=False), \
                patch.object(node,"trade_wallet",return_value={"ok":True,"address":"mock"}), \
                patch.object(node,"run",return_value={"ok":True,"positions":["3"]}) as run:
            engines.execute_rh("reenter",dict(id="row",ids=["1","2"],pool="pair"),"mock",cfg)
            eng.portfolio_of.assert_not_called()
            args=run.call_args.args[1]
            self.assertEqual(args[args.index("--pool")+1],"pair")
            self.assertEqual(args[args.index("--ids")+1],"1,2")

"""Stage 3. No network, keys, subprocesses or real signing."""
import json
import os
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import patch

from lp_terminal import web
from lp_terminal.core import auto, execution, notify, preflight


class Operations(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        def replace(target, name, *args, **kw):
            mock = patch.object(target, name, *args, **kw)
            self.addCleanup(mock.stop)
            return mock.start()
        replace(web, "DATA", self.root)
        replace(web, "init_runtime")
        replace(preflight, "_until", {})
        replace(notify, "_recent", {})
        self.practice = replace(web, "practice_mode", return_value=False)
        self.dispatch = replace(web, "_dispatch", return_value={"ok": True})
        self.messages = replace(notify, "_enqueue", return_value=True)
        self.probe = replace(preflight, "probe", return_value={
            "timestamp":time.time(), "tick":0, "activeBin":0})
        env = patch.dict(os.environ, LP_SNAPSHOT_MAX_AGE_SEC="30", LP_OFFLINE="1")
        env.start()
        self.addCleanup(env.stop)

    def trade(self, chain="bnb", action="open", decision=None, **extra):
        return web.run_trade_action(chain, action, {"pool":"fixture", "id":"p-1", **extra},
                                    decision=decision)

    def rejected(self, result, reason):
        self.assertFalse(result["ok"])
        self.assertIs(result["sent"], False)
        self.assertIs(result["retryable"], True)
        self.assertFalse(result.get("requiresAttention"))
        self.assertEqual(result["reason"], reason)

    def test_invalid_pool_does_not_poison_next_pool(self):
        self.probe.side_effect = [{"error":"invalid_pool"},self.probe.return_value]
        self.rejected(self.trade(pool="bad"),"invalid_pool")
        self.assertTrue(self.trade(pool="valid")["ok"])
        self.dispatch.assert_called_once()

    def test_all_chain_probe_contracts(self):
        for chain in ("solana", "rh", "elysium", "bnb"):
            with self.subTest(chain=chain):
                self.assertTrue(self.trade(chain)["ok"])
                self.probe.assert_called_with(chain, "fixture")
        self.assertEqual(self.dispatch.call_count,4)

    def test_stale_before_dispatch(self):
        self.probe.return_value["timestamp"] -= 60
        for action in ("open","tight-open","reenter","flip","auto","claim","closeswap"):
            self.rejected(self.trade(action=action, _auto=action in ("claim","closeswap")),
                          "stale_snapshot")
        self.dispatch.assert_not_called()
        self.messages.assert_not_called()

    def test_auto_decision_age_independent_of_probe(self):
        self.rejected(self.trade(action="claim",_auto=True,decision={"t": time.time()-60}),"stale_decision")
        self.rejected(self.trade(action="claim",_auto=True,decision={"partial":True}),"invalid_decision_snapshot")
        self.probe.assert_not_called()
        self.dispatch.assert_not_called()

    def test_configured_age_and_invalid_config(self):
        with patch.dict(os.environ,LP_SNAPSHOT_MAX_AGE_SEC="4"):
            self.probe.return_value["timestamp"] -= 5
            self.rejected(self.trade(), "stale_snapshot")
        for value in ("NaN","inf","0","400",""):
            with patch.dict(os.environ,LP_SNAPSHOT_MAX_AGE_SEC=value):
                self.rejected(self.trade(), "invalid_age_limit")
        self.dispatch.assert_not_called()

    def test_missing_pool_and_future_head(self):
        self.rejected(self.trade(pool=""),"missing_pool")
        self.probe.return_value["timestamp"] += 60
        self.rejected(self.trade(),"stale_snapshot")

    def test_missing_bin_fails_closed(self):
        del self.probe.return_value["activeBin"]
        self.rejected(self.trade("solana"),"rpc_degraded")
        self.dispatch.assert_not_called()

    def test_429_cooldown_is_chain_local_and_recovers(self):
        good = self.probe.return_value
        self.probe.side_effect = [{"error":"429"},good,good]
        with patch.object(preflight.time,"monotonic",return_value=100) as clock:
            self.rejected(self.trade(),"rpc_429")
            self.rejected(self.trade(),"rpc_circuit_open")
            self.assertEqual(self.probe.call_count,1)
            self.assertTrue(self.trade("rh")["ok"])
            clock.return_value=131
            self.assertTrue(self.trade()["ok"])
        self.assertEqual(self.dispatch.call_count,2)

    def test_probe_timeout_and_degraded(self):
        self.probe.side_effect=[TimeoutError(),{"degraded":True}]
        for chain in ("rh","solana"):
            self.rejected(self.trade(chain),"rpc_degraded")
            self.rejected(self.trade(chain),"rpc_circuit_open")
        self.dispatch.assert_not_called()

    def test_degraded_names_the_cause_but_never_a_raw_message(self):
        self.probe.side_effect=[{"error":"degraded","detail":"auth"},{"error":"degraded","detail":"https://rpc/?api-key=SECRET"}]
        first=self.trade("solana")
        self.assertEqual(first["reason"],"rpc_degraded")
        self.assertIn("RPC menolak kuncinya",first["error"])
        self.assertIn("RPC menolak kuncinya",self.trade("solana")["error"])
        self.assertEqual(self.trade("rh")["error"],"Preflight: rpc_degraded")
        self.dispatch.assert_not_called()

    def test_pause_during_probe(self):
        def pause(*_):
            web.set_auto_pause(True)
            return {"tick":0,"timestamp":time.time()}
        self.probe.side_effect=pause
        self.rejected(self.trade(_auto=True),"auto_paused")
        self.dispatch.assert_not_called()

    def test_expired_during_build_and_context_reset(self):
        def build(*_):
            env = execution.child_env({})
            self.assertGreater(int(env["LP_SIGN_DEADLINE_MS"]),0)
            Path(env["LP_EXEC_TRACE"]+".expired").touch()
            return execution.unknown()
        self.dispatch.side_effect=build
        self.rejected(self.trade(),"expired_before_signature")
        self.assertFalse(execution.child_env({})["LP_SIGN_DEADLINE_MS"])
        self.messages.assert_not_called()

    def test_trace_precedes_expiry_marker(self):
        def build(*_):
            trace=execution.child_env({})["LP_EXEC_TRACE"]
            Path(trace+".expired").touch()
            Path(trace).write_text(json.dumps({"stage":"close","hash":"0x"+"a"*64,"confirmed":True}))
            return execution.unknown("swap")
        self.dispatch.side_effect=build
        result=self.trade()
        self.assertTrue(result["requiresAttention"])
        self.assertFalse(result["retryable"])
        self.assertIn("Completed: close",self.messages.call_args.args[0])

    def test_practice_bypass(self):
        self.practice.return_value=True
        self.dispatch.return_value={"ok":True,"dryRun":True}
        self.assertTrue(self.trade()["dryRun"])
        self.probe.assert_not_called()
        self.messages.assert_not_called()

    def test_manual_exit_unchanged(self):
        self.assertTrue(self.trade(action="close")["ok"])
        self.probe.assert_not_called()

    def test_partial_alert_details_and_duplicate_suppression(self):
        tx="0x"+"b"*64
        self.dispatch.return_value={"ok":False,"status":"partial","stage":"swap",
            "completedStages":["close"],"hash":tx,"leftover":{"amount":"75","token":"0x"+"d"*40},
            "error":"private details","debug":"private details"}
        self.trade()
        self.messages.assert_called_once()
        msg=self.messages.call_args.args[0]
        for part in ("partial","Chain: bnb","Position: p-1","Completed: close","uncertain: swap",tx,"75 raw"):
            self.assertIn(part,msg)
        self.assertNotIn("private details",msg)

    def test_unsafe_strings_are_never_forwarded(self):
        bad="sensitive details"
        self.dispatch.return_value={"ok":False,"requiresAttention":True,"stage":bad,
            "leftover":{"amount":bad},"completedStages":[bad],"error":bad}
        self.trade(action="close",id=bad)
        self.assertNotIn(bad,self.messages.call_args.args[0])

    def test_attention_and_unknown_rate_limit(self):
        with patch.object(notify.time,"monotonic",return_value=100) as clock:
            for row in ({"requiresAttention":True},{"status":"confirmation_unknown"}):
                self.assertTrue(notify.critical("rh","p",row))
                self.assertFalse(notify.critical("rh","p",row))
            clock.return_value=161
            self.assertTrue(notify.critical("rh","p",row))
        self.assertEqual(self.messages.call_count,3)

    def test_telegram_failure_does_not_change_outcome(self):
        self.messages.side_effect=RuntimeError()
        self.dispatch.side_effect=TimeoutError()
        self.assertTrue(self.trade()["requiresAttention"])

    def test_switch_alert_only_on_change(self):
        for value in (False,True,True,False):
            web.set_auto_pause(value)
        self.assertEqual(self.messages.call_count,2)
        for call,status in zip(self.messages.call_args_list,("paused","resumed")):
            self.assertIn(status,call.args[0])
            self.assertIn("global",call.args[0])

    def test_auto_exception_attention(self):
        store=auto.Store(self.root/"rh")
        store.set_rule("p",{"tp":1},{},1)
        def fail(*_):
            raise TimeoutError()
        auto.run_once(store,[{"id":"p","pnlPct":10,"state":"in"}],False,100000,fail)
        self.assertEqual(store.view()["rules"]["p"]["status"],"attention")
        self.assertIn("confirmation_unknown",self.messages.call_args.args[0])

    def test_offline_telegram_transport(self):
        with patch.object(notify.urllib.request,"urlopen") as request:
            self.assertFalse(notify.send("fixture"))
            request.assert_not_called()

    def test_background_429_blocks_signing(self):
        preflight.observe("solana", {"rpc":{"rateLimited":True}})
        preflight.observe("rh", RuntimeError("HTTP 429"))
        for chain in ("solana","rh"):
            self.rejected(self.trade(chain),"rpc_circuit_open")
        self.probe.assert_not_called()
        self.dispatch.assert_not_called()

    def test_concurrent_read_trips_during_probe(self):
        def trip(*_):
            preflight.observe("bnb",{"rpc":{"degraded":True}})
            return {"timestamp":time.time(),"tick":1}
        self.probe.side_effect=trip
        self.rejected(self.trade(),"rpc_circuit_open")
        self.dispatch.assert_not_called()

    def test_not_ready_auto_does_not_burn_retry_budget(self):
        store=auto.Store(self.root/"rh")
        store.set_rule("p",{"tp":1},{},1)
        auto.run_once(store,[{"id":"p","pnlPct":10,"state":"in"}],False,100000,
                      lambda *_: preflight.rejected("rpc_circuit_open"))
        rule=store.view()["rules"]["p"]
        self.assertEqual(rule["status"],"armed")
        self.assertFalse(rule.get("fails"))
        self.messages.assert_not_called()

    def test_a_clicked_solana_reentry_starts_over_once_from_a_new_price(self):
        expired={"ok":False,"sent":False,"retryable":True,"status":"expired","error":"x"}
        moved={**expired,"status":"price_moved"}
        def play(answers, mark=None, chain="solana", action="reenter", trace_text="", **extra):
            seen=[]
            def build(*_):
                trace=execution.child_env({})["LP_EXEC_TRACE"]
                self.assertFalse(Path(trace+".expired").exists())
                seen.append(1)
                if mark and len(seen)==1:
                    Path(trace+".expired").write_text(mark)
                Path(trace).write_text(trace_text)
                return dict(answers[min(len(seen),len(answers))-1])
            self.dispatch.side_effect=build
            self.probe.reset_mock()
            result=self.trade(chain,action,**extra)
            return result, len(seen), self.probe.call_count
        for first,mark in ((expired,"expired"),(moved,None)):
            result,runs,gates=play([first,{"ok":True,"noop":True}],mark)
            self.assertEqual((result["ok"],runs,gates),(True,2,2))
        result,runs,_=play([moved])
        self.assertEqual((result["ok"],result["sent"],runs),(False,False,2))
        sent=json.dumps({"stage":"close_position","hash":"1"*88,"confirmed":False})
        for kw in (dict(mark="circuit"),dict(chain="rh"),dict(action="open"),dict(_auto=True,decision={"t":time.time()}),
                   dict(trace_text=sent)):
            self.assertEqual(play([expired,{"ok":True}],**kw)[1],1,kw)
        for bad in ({"sent":True},{"requiresAttention":True},{"signatures":["s"]},{"status":"position_missing"}):
            self.assertEqual(play([{**expired,**bad},{"ok":True}])[1],1,bad)

    def test_circuit_trip_while_building(self):
        def build(*_):
            trace=execution.child_env({})["LP_EXEC_TRACE"]
            preflight.observe("bnb",{"error":"HTTP 429"})
            self.assertTrue(Path(trace+".tripped").exists())
            Path(trace+".expired").write_text("circuit")
            return execution.unknown()
        self.dispatch.side_effect=build
        self.rejected(self.trade(),"rpc_circuit_open")
        self.assertFalse(preflight._builds)
        self.messages.assert_not_called()

"""Run the actual persisted signer interlock with in-memory RPC replies only."""
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

from lp_terminal.core import cockpit, execution, solana_recovery as recovery

SIG = "a"*88
OK = {"confirmationStatus":"finalized","err":None}
FAIL = {"confirmationStatus":"finalized","err":{"InstructionError":[1,"Rejected"]}}


class Recovery(unittest.TestCase):
    def setUp(self):
        tmp=tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root=Path(tmp.name)
        self.directory=self.root/"solana"
        self.file=self.directory/"execution.json"
        self.trace=self.directory/"execution-events.jsonl"
        self.height=150
        self.statuses=[None]
        self.receipt=None

    def read(self, method, params):
        if method=="getGenesisHash":
            return "5eykt4UsFv8P8NJdTREpY1vzqKqZKvdp"
        if method=="getSignatureStatuses":
            self.assertTrue(params[1]["searchTransactionHistory"])
            return {"value":self.statuses}
        if method=="getBlockHeight":
            self.assertEqual(params[0]["commitment"],"finalized")
            return self.height
        if method=="getTransaction":
            self.assertEqual(params[0],SIG)
            return self.receipt
        self.fail("Unexpected RPC method")

    def start(self, final=True, expiry=100, before=False):
        def submit():
            events=[]
            if before:
                for confirmed in [False,True]:
                    events.append(dict(hash="b"*88,stage="close_position",confirmed=confirmed))
            event=dict(hash=SIG,stage="open",confirmed=False,finalOpen=final)
            if expiry is not None:
                event["lastValidBlockHeight"]=expiry
            events.append(event)
            self.trace.write_text("".join(json.dumps(e)+"\n" for e in events))
            return execution.unknown("open")
        result=execution.guarded(self.root,"solana","reenter" if before else "open",{},submit)
        self.assertTrue(result["requiresAttention"])

    def check(self):
        return recovery.check(self.root,self.read)

    def state(self):
        return json.loads(self.file.read_text())

    def test_reverted_auto_releases_legacy(self):
        self.start(False,None)
        self.statuses=[FAIL]
        self.assertEqual(self.check(),"reverted")
        self.assertFalse(self.state()["requiresAttention"])
        self.assertTrue(execution.guarded(self.root,"solana","open",{},lambda:{"ok":True})["ok"])

    def test_delayed_final_success_deduplicates(self):
        self.start()
        self.statuses=[OK]
        self.assertEqual(self.check(),"confirmed")
        self.assertFalse(self.state()["requiresAttention"])
        fn=Mock()
        self.assertTrue(execution.guarded(self.root,"solana","open",{},fn)["locked"])
        fn.assert_not_called()
        self.assertTrue(cockpit.status(self.root,{"solana":Mock(view=lambda:{"rules":{}})},False)["solanaRecovery"])

    def test_reentry_complete(self):
        self.start(before=True)
        self.statuses=[OK,OK]
        self.assertEqual(self.check(),"confirmed")

    def test_reentry_close_only_stays_locked(self):
        self.start(before=True)
        self.statuses=[OK,FAIL]
        self.assertEqual(self.check(),"partial")
        self.assertTrue(self.state()["requiresAttention"])

    def test_one_slice_does_not_prove_ladder(self):
        self.start(False)
        self.statuses=[OK]
        self.assertEqual(self.check(),"partial")
        self.assertTrue(self.state()["requiresAttention"])

    def test_absence_without_expiry_never_unlocks(self):
        self.start(False,None)
        self.assertIsNone(self.check())
        self.assertTrue(self.state()["requiresAttention"])

    def test_expired_requires_two_spaced_history_checks(self):
        self.start()
        self.height=100
        self.assertIsNone(self.check())
        self.assertNotIn("missingHeight",self.state())
        self.height=150
        self.check()
        self.height=151
        self.assertIsNone(self.check())
        self.assertTrue(self.state()["requiresAttention"])
        self.height=160
        self.assertEqual(self.check(),"expired")
        self.assertFalse(self.state()["requiresAttention"])

    def test_expired_open_keeps_only_public_evidence_after_toast(self):
        def submit():
            self.trace.write_text(json.dumps(dict(hash=SIG,stage="open",confirmed=False,
                                                  lastValidBlockHeight=100,slice=1,slices=3)))
            return execution.unknown("open", delivery={"result":"rate_limited","forwards":1,
                                                       "raw":"discard"})
        execution.guarded(self.root,"solana","open",{},submit)
        self.check()
        self.height+=10
        self.assertEqual(self.check(),"expired")
        stores={"solana":Mock(view=lambda:{"rules":{}})}
        with patch.object(cockpit.time,"time",return_value=self.state()["resolvedAt"]+180):
            data=cockpit.status(self.root,stores,False)
        self.assertIsNone(data["solanaRecovery"])
        self.assertEqual(data["items"],[])
        history=data["lastSolanaExpiry"]
        self.assertEqual(history["hashes"],[SIG])
        self.assertEqual(history["delivery"],{"result":"rate_limited","forwards":1})
        self.assertNotIn("discard",str(self.state()))
        execution.guarded(self.root,"solana","open",{},lambda:{"ok":True})
        self.assertIsNone(cockpit.status(self.root,stores,False)["lastSolanaExpiry"])

    def test_found_receipt_vetoes_expiry(self):
        self.start()
        self.check()
        self.receipt={"meta":{"err":None}}
        self.height+=30
        self.assertIsNone(self.check())
        self.assertTrue(self.state()["requiresAttention"])

    def test_pending_or_invalid_status(self):
        self.start()
        for item in ({"confirmationStatus":"confirmed","err":None},{"confirmationStatus":"finalized"}):
            self.statuses=[item]
            self.assertIsNone(self.check())
            self.assertTrue(self.state()["requiresAttention"])

    def test_wrong_chain_and_missing_trace(self):
        self.start()
        self.assertIsNone(recovery.check(self.root,lambda *_:"other"))
        self.trace.unlink()
        self.assertIsNone(self.check())
        self.assertTrue(self.state()["requiresAttention"])

    def test_manual_review_wins_race(self):
        self.start()
        self.statuses=[FAIL]
        def race(method,params):
            if method=="getSignatureStatuses":
                cockpit.reconcile(self.root,"solana",dict(verified=True,operationId=self.state()["operationId"]))
            return self.read(method,params)
        self.assertIsNone(recovery.check(self.root,race))
        self.assertEqual(self.state()["status"],"reviewed")

    def test_verified_final_receipt_without_archive_status(self):
        self.start()
        self.receipt={"transaction":{"signatures":[SIG]},"meta":{"err":None}}
        self.assertEqual(self.check(),"confirmed")

    def test_wrong_signature_receipt_cannot_release(self):
        self.start()
        self.receipt={"transaction":{"signatures":["b"*88]},"meta":{"err":None}}
        self.assertIsNone(self.check())
        self.assertTrue(self.state()["requiresAttention"])

    def test_missing_history_support_is_not_expiry(self):
        self.start()
        def recent(method,params):
            if method=="getSignatureStatuses":
                if len(params)==2:
                    raise ValueError("archive disabled")
                self.assertEqual(params,[[SIG]])
                return {"value":self.statuses}
            return self.read(method,params)
        self.assertIsNone(recovery.check(self.root,recent))
        self.assertNotIn("missingHeight",self.state())
        self.statuses=[OK]
        self.assertEqual(recovery.check(self.root,recent),"confirmed")

    def test_slice_progress_counts_final_chunks_only(self):
        leg=dict(stage="open",slice=1,slices=3,confirmed=False,endOfSlice=False,hash="a")
        log=[leg,{**leg,"confirmed":True},{**leg,"hash":"b","endOfSlice":True}]
        self.assertEqual(execution.ladder_progress(log),{"completed":0,"total":3})
        self.assertEqual(execution.ladder_progress(log,["b"]),{"completed":1,"total":3})

    def test_late_confirmation_marks_one_of_three_and_keeps_review(self):
        self.start(False)
        leg=execution.events(self.trace)[0]
        leg.update(slice=1,slices=3,endOfSlice=True)
        self.trace.write_text(json.dumps(leg)+"\n")
        self.statuses=[OK]
        self.assertEqual(self.check(),"partial")
        self.assertEqual(self.state()["ladder"],{"completed":1,"total":3})
        self.assertTrue(self.state()["requiresAttention"])

    def test_offline_never_contacts_rpc(self):
        with patch.object(recovery.urllib.request,"urlopen") as sender:
            with self.assertRaises(ValueError):
                recovery._read("getGenesisHash",[])
            sender.assert_not_called()

    def test_known_unsent_nonzero_exit_does_not_lock(self):
        result=execution.final_result(json.dumps(dict(ok=False,status="simulation_failed",
            sent=False,retryable=True,stage="open")),1)
        for _ in range(2):
            reply=execution.guarded(self.root,"solana","open",{},lambda:result)
            self.assertFalse(reply["sent"])
            self.assertFalse(self.state()["requiresAttention"])
            self.assertFalse(reply.get("locked"))

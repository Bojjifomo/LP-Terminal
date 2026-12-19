import io
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from lp_terminal import web
from lp_terminal.core import auto, execution, cockpit


class Cockpit(unittest.TestCase):
    """Run the actual handler over memory streams without sockets or signers."""
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.stores = {c:auto.Store(self.root/c) for c in web.chains.CHAIN_ORDER}
        for k,v in [("DATA",self.root),("STORES",self.stores),("init_runtime",lambda:None),
                    ("practice_mode",lambda:True)]:
            p=patch.object(web,k,v)
            p.start()
            self.addCleanup(p.stop)

    def request(self,path,body=None,header=True):
        class Handler(web.Handler):
            def setup(s):
                data = json.dumps(body).encode() if body is not None else b""
                method = "POST" if data else "GET"
                headers = "X-LP-Trade: 1\r\n" if header else ""
                s.rfile=io.BytesIO((f"{method} /api/{path} HTTP/1.0\r\n{headers}"
                                    f"Content-Length: {len(data)}\r\n\r\n").encode()+data)
                s.wfile=io.BytesIO()
            def finish(s):
                self.response=s.wfile.getvalue()
        Handler(None,("127.0.0.1",1),None)
        headers,raw=self.response.split(b"\r\n\r\n",1)
        return int(headers.split()[1]),json.loads(raw)

    def test_practice_empty(self):
        code,data=self.request("execution")
        self.assertEqual((code,data["practice"],data["items"]),(200,True,[]))

    def test_all_pause_preserves_individual_rules(self):
        self.stores["rh"].set_global({"paused":True})
        for flag in (True,False):
            self.assertEqual(self.request("auto/pause-all",{"paused":flag})[0],200)
            self.assertEqual(self.request("execution")[1]["paused"],flag)
        self.assertTrue(self.stores["rh"].view()["global"]["paused"])

    def test_pause_denied_without_header(self):
        self.assertEqual(self.request("auto/pause-all",{"paused":True},False)[0],403)

    def test_lock(self):
        with execution.exclusive(self.root/"bnb"/"execution.lock"):
            self.assertTrue(self.request("execution")[1]["items"][0]["locked"])
            self.assertEqual(self.request("execution/reconcile?chain=bnb",{"chain":"bnb"})[0],400)

    def test_manual_reconcile(self):
        execution.guarded(self.root,"bnb","swap",{},lambda:execution.unknown("swap"))
        item=self.request("execution")[1]["items"][0]
        self.assertTrue(item["requiresAttention"])
        cmd=dict(chain="bnb",operationId=item["operationId"])
        url="execution/reconcile?chain=bnb"
        self.assertEqual(self.request(url,cmd)[0],400)
        cmd.update(verified=True)
        self.assertFalse(self.request(url,cmd)[1]["retried"])
        self.assertEqual(self.request(url,cmd)[0],400)
        self.assertEqual(self.request("execution")[1]["items"],[])

    def test_roadmap(self):
        data={"capital":1200,"action":"open","regime":"bond_stress"}
        self.assertFalse(self.request("execution/preview",data)[1]["check"]["ok"])
        data.update(counterThesis="Price jump",volTriageNote="Reduce exposure")
        self.assertTrue(self.request("execution/preview",data)[1]["check"]["ok"])

    def test_mode_change(self):
        self.assertEqual(self.request("trade/open",{"expectedPractice":False})[0],409)

    def test_runner_observes_pause(self):
        cockpit.pause(self.root,True)
        with patch.object(web,"practice_mode",return_value=False),patch.object(web,"_dispatch") as fn:
            r=web.run_trade_action("rh","claim",{"_auto":True})
            self.assertTrue(r["notReady"])
            fn.assert_not_called()

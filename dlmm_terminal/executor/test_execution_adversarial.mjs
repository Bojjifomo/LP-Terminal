import test from "node:test";
import assert from "node:assert/strict";
import {submit,sendOnce,chunks,checkPrice,checkQuote,childResult,proceeds} from "./safety.mjs";
function mock(err,seen) {
  const tx={serialize:()=>new Uint8Array([1]),signature:new Uint8Array(64).fill(1),sign(){this.count++},count:0};
  const rpc={getLatestBlockhash:async()=>({blockhash:"fake",lastValidBlockHeight:10}),
    getBlockHeight:async()=>5,sendRawTransaction:async()=>{rpc.sent++;throw Error(err)},sent:0,
    getSignatureStatuses:async()=>({value:[seen]})};
  return {rpc,tx};
}
for(const error of ["429","GOAWAY","timeout","expired"]) test("ambiguous "+error,async()=>{
  const {tx,rpc}=mock(error);
  await assert.rejects(sendOnce(rpc,tx,[{}],"open"),{sent:true,status:"confirmation_unknown"});
  assert.equal(tx.count,1);
  assert.equal(rpc.sent,1);
});
test("already landed",async()=>{
  const {rpc,tx}=mock("timeout",{confirmationStatus:"confirmed",err:null});
  assert((await sendOnce(rpc,tx,[{}],"flip")).length>=80);
  assert.equal(rpc.sent,1);
});
test("reverted",async()=>{
  const {rpc,tx}=mock("timeout",{confirmationStatus:"finalized",err:{}});
  await assert.rejects(sendOnce(rpc,tx,[{}],"swap"),{status:"reverted"});
});
test("expired preflight",async()=>{
  const {rpc,tx}=mock();
  await assert.rejects(submit(rpc,tx,{lastValidBlockHeight:4},"open"));
  assert.equal(rpc.sent,0);
});
test("single bin",()=>{
  assert.deepEqual(chunks(5,1,true),[{minBinId:6,maxBinId:6}]);
  assert.deepEqual(chunks(5,1,false),[{minBinId:4,maxBinId:4}]);
});
test("inclusive chunk boundaries",()=>{
  for (const x of [true,false]) for (const width of [2,68,69,70,138,139]) {
    const c=chunks(-10,width,x);
    assert.equal(c.reduce((n,r)=>n+r.maxBinId-r.minBinId+1,0),width);
    assert(c.every(r=>x?r.minBinId>-10:r.maxBinId< -10));
  }
});
test("empty range",()=>assert.throws(()=>chunks(0,0,false)));
test("flip price jump",()=>assert.throws(()=>checkPrice(0,50,25,3)));
test("loss includes slippage",()=>{
  assert.throws(()=>checkQuote(9215n,10000,5,Date.now()));
  checkQuote(9500n,10000,5,Date.now());
});
test("stale quote",()=>assert.throws(()=>checkQuote(100n,100,5,Date.now()-20000)));
test("failed or truncated child",()=>{
  assert(!childResult('{"ok":true}',1).ok);
  assert(!childResult('{"ok":true}\n{',0).ok);
});
test("confirmed raw delta excludes previous wallet balance",async()=>{
  const row=n=>({mint:"T",owner:"A",uiTokenAmount:{amount:String(n)}});
  const rpc={getTransaction:async()=>({transaction:{message:{accountKeys:["A"]}},meta:{
    preBalances:[100],postBalances:[110],preTokenBalances:[row(500)],postTokenBalances:[row(507)]}})};
  assert.equal((await proceeds(rpc,"fake","A")).tokens.T,7n);
});
test("HTTP 429 retry is bounded and preserves payload", async()=>{
  const {resilientFetch}=await import("./rpc.mjs");
  let calls=0;
  const r=await resilientFetch("mock",{body:"identical bytes"},{maxTries:3,sleepFn:async()=>{},
    fetchImpl:async(_,init)=>{calls++;assert.equal(init.body,"identical bytes");return {status:429}}});
  assert.equal(calls,3);
  assert.equal(r.status,429);
});

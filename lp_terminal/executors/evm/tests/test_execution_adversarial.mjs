import test from "node:test";
import assert from "node:assert/strict";
import {broadcast,receipt,checkTick,withdrawal,attributable,minimum,limit,checkQuote,floorAmount} from "../safety.mjs";
const q=1n<<96n;
for (const error of ["429","GOAWAY","timeout"]) test("single submission "+error,async()=>{
  let sent=0;
  const wallet={populateTransaction:async x=>x,signTransaction:async()=>"fake",
    provider:{broadcastTransaction:async()=>{sent++;throw Error(error)}}};
  await assert.rejects(broadcast(wallet,{},()=>"fake","test"),{requiresAttention:true});
  assert.equal(sent,1);
});
test("timeout after acceptance",async()=>{
  await assert.rejects(receipt({hash:"h",wait:async()=>{throw Error("timeout")}}),{sent:true});
});
test("reverted receipt",async()=>{
  await assert.rejects(receipt({hash:"h",wait:async()=>({hash:"h",status:0})}),/Reverted/);
});
test("receipt mismatch",async()=>{
  await assert.rejects(receipt({hash:"h",wait:async()=>({hash:"k",status:1})}));
});
test("preexisting balance",()=>assert.equal(attributable(10000n,11500n,1000n),1000n));
test("stale balance",()=>assert.throws(()=>attributable(100n,100n,10n)));
test("price jump",()=>assert.throws(()=>checkTick(10,400)));
test("quote expired",()=>assert.throws(()=>checkQuote(Date.now()-20000,"a","a",100n,99n)));
test("changed router",()=>assert.throws(()=>checkQuote(Date.now(),"a","b",100n,99n)));
test("slippage spike",()=>assert.throws(()=>checkQuote(Date.now(),"a","a",90n,99n)));
test("exact large units",()=>{
  const n=10n**32n+17n;
  assert.equal(minimum(n,true,q,0,1),n-n/100n);
  assert.equal(minimum(n,false,q*2n,0,1),(n*99n+399n)/400n);
});
test("dust",()=>assert.equal(floorAmount(1n),1n));
test("invalid limits",()=>{for(const p of [0,-1,Infinity,NaN,5.1]) assert.throws(()=>limit(p));});
test("one-sided close",()=>{
  const m=withdrawal({tickLower:100,tickUpper:200,liquidity:1000000n},q);
  assert(m.amount0Min>0n && m.amount1Min===0n);
});
test("in-range close",()=>{
  const m=withdrawal({tickLower:-100,tickUpper:100,liquidity:1000000n},q);
  assert(m.amount0Min>0n && m.amount1Min>0n);
});
test("zero loss reference and exact dust rejection",async()=>{
  for(const path of ["../lib.mjs","../../../../elysium_terminal/executor/lib.mjs"]) {
    const {minOutFor}=await import(path);
    assert.equal(minOutFor(100n,true,q,0,0).minOut,100n);
    assert.equal(minOutFor(1n,true,q/2n,0,5).minOut,0n);
  }
});
test("live counterpart bridges retry only simulation",async()=>{
  for(const path of ["../lib.mjs","../../../../elysium_terminal/executor/lib.mjs","../../../../rh_terminal/executor/lib.mjs"]) {
    const {sendTx}=await import(path);
    let broadcasts=0;
    const signer={address:"mock",populateTransaction:async x=>x,signTransaction:async()=>"0x01",
      provider:{call:async()=>"0x",estimateGas:async()=>10n,getTransactionCount:async()=>0,
        broadcastTransaction:async()=>{broadcasts++;throw Error("GOAWAY")}}};
    await assert.rejects(sendTx(signer,{to:"mock",data:"0x"},{retries:3}),{sent:true});
    assert.equal(broadcasts,1);
  }
});

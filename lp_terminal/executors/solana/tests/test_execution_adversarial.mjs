import test from "node:test";
import assert from "node:assert/strict";
import {submit,sendOnce,chunks,checkPrice,checkQuote,childResult,proceeds} from "../safety.mjs";
function mock(err,seen) {
  const tx={serialize:()=>new Uint8Array([1]),signature:new Uint8Array(64).fill(1),sign(){this.count++},count:0};
  const rpc={getLatestBlockhash:async()=>({blockhash:"fake",lastValidBlockHeight:10}),
    getBlockHeight:async level=>level==="finalized"?11:5,sendRawTransaction:async()=>{rpc.sent++;throw Error(err)},sent:0,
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
  const rpc={getTransaction:async()=>({transaction:{signatures:["fake"],message:{accountKeys:["A"]}},meta:{
    err:null,preBalances:[100],postBalances:[110],preTokenBalances:[row(500)],postTokenBalances:[row(507)]}})};
  assert.equal((await proceeds(rpc,"fake","A")).tokens.T,7n);
});
test("HTTP 429 retry is bounded and preserves payload", async()=>{
  const {resilientFetch}=await import("../rpc.mjs");
  let calls=0;
  const r=await resilientFetch("mock",{body:"identical bytes"},{maxTries:3,sleepFn:async()=>{},
    fetchImpl:async(_,init)=>{calls++;assert.equal(init.body,"identical bytes");return {status:429}}});
  assert.equal(calls,3);
  assert.equal(r.status,429);
});

test("3% pool cost leaves a smaller slippage budget, never a lower floor",async()=>{
  const {quoteFloor,remainingBps}=await import("../safety.mjs");
  const floor=quoteFloor(10000,5);
  assert.equal(floor,9500n);
  const bps=remainingBps(9700n,floor);
  assert.equal(bps,206);
  checkQuote(9700n*(10000n-BigInt(bps))/10000n,10000,5,Date.now());
  assert.equal(remainingBps(11000n,floor),300);
  assert.throws(()=>remainingBps(9499n,floor));
});
test("matched RPC simulation rejection is different from a refusal after GOAWAY",async()=>{
  const {countingFetch,trackedSend}=await import("../rpc.mjs");
  for(const scenario of ["first","retry","wrong-id","malformed","duplicate"]) {
    let tries=0;
    const request=countingFetch("mock",async()=>{
      if (++tries===1 && scenario==="retry") throw Error("GOAWAY");
      return Response.json({id:scenario==="wrong-id"?2:1,jsonrpc:"2.0",
        error:{code:-32002,data:scenario==="malformed"?{}:{err:scenario==="duplicate"?"AlreadyProcessed":"BlockhashNotFound"}}});
    });
    const attempt=trackedSend(async()=>{
      await request("mock",{body:JSON.stringify({id:1,method:"sendTransaction"})});
      throw Error("SDK exception");
    });
    await assert.rejects(attempt,e=>scenario==="first"?e.rejection==="BlockhashNotFound":!e.rejection);
  }
});
test("HTTP receipt confirms after status endpoint failure",async()=>{
  const {rpc,tx}=mock("timeout");
  rpc.getSignatureStatuses=async()=>{throw Error("429")};
  rpc.getTransaction=async sig=>({transaction:{signatures:[sig]},meta:{err:null}});
  assert.ok(await sendOnce(rpc,tx,[{}],"swap"));
  assert.equal(rpc.sent,1);
});
test("HTTP-only confirmation does not require websocket subscriptions",async()=>{
  const {rpc,tx}=mock("",{confirmationStatus:"confirmed",err:null});
  const fs=await import("node:fs");
  const root=fs.mkdtempSync((await import("node:os")).tmpdir()+"/sol-http-");
  const original=process.env.LP_EXEC_TRACE;
  try {
    const file=process.env.LP_EXEC_TRACE=root+"/events";
    fs.writeFileSync(file,"");
    rpc.sendRawTransaction=async(_,options)=>{
      rpc.sent++;
      assert.equal(options.preflightCommitment,"confirmed");
      return JSON.parse(fs.readFileSync(file,"utf8")).hash;
    };
    const sig=await sendOnce(rpc,tx,[{}],"open",true);
    const events=fs.readFileSync(file,"utf8").trim().split("\n").map(x=>JSON.parse(x));
    assert.equal(events[1].hash,sig);
    assert.equal(events[1].confirmed,true);
    assert.equal(rpc.sent,1);
  } finally {
    fs.rmSync(root,{recursive:true});
    if(original===undefined) delete process.env.LP_EXEC_TRACE;
    else process.env.LP_EXEC_TRACE=original;
  }
});

test("a stalled status read cannot block independent atomic position evidence",async()=>{
  const {rpc,tx}=mock("timeout");
  rpc.getSignatureStatuses=()=>new Promise(()=>{});
  let removed=false;
  rpc.onSignature=()=>12;
  rpc.removeSignatureListener=async id=>{removed=id===12;};
  const slice={number:1,count:3,last:true,probe:async()=>true};
  const sig=await sendOnce(rpc,tx,[{}],"open",false,slice);
  assert.equal(rpc.sent,1);
  assert.equal(tx.count,1);
  assert.ok(sig && removed);
});
test("SDK notification for a reverted transaction cannot advance the ladder",async()=>{
  const {rpc,tx}=mock("timeout");
  rpc.onSignature=(sig,cb,level)=>{
    assert.equal(level,"confirmed");
    queueMicrotask(()=>cb({err:{InstructionError:[0,"Rejected"]}}));
    return 1;
  };
  await assert.rejects(sendOnce(rpc,tx,[{}],"open"),{status:"reverted",sent:true});
  assert.equal(rpc.sent,1);
});

test("ladder keeps the SDK forwarding window instead of giving up at three retries",async()=>{
  const {tx,rpc}=mock();
  let options;
  rpc.sendRawTransaction=async(_,o)=>{options=o;throw Error("lost acknowledgement")};
  rpc.getSignatureStatuses=async()=>({value:[options.maxRetries==null?{confirmationStatus:"confirmed",err:null}:null]});
  assert.ok(await sendOnce(rpc,tx,[{}],"open"));
  assert.equal(options.skipPreflight,false);
  assert.equal(options.preflightCommitment,"confirmed");
  assert.equal(tx.count,1);
});

test("a dropped packet can land with the exact same serialized signature",async()=>{
  const {tx,rpc}=mock();
  let sends=[],checks=0;
  rpc.sendRawTransaction=async(raw,opts)=>{
    sends.push([Buffer.from(raw),opts]);
    throw Error("timeout");
  };
  rpc.getBlockHeight=async level=>level==="finalized" && ++checks>1 ? 20 : 5;
  rpc.getSignatureStatuses=async()=>({value:[sends.length===2?{confirmationStatus:"confirmed",err:null}:null]});
  rpc.getTransaction=async()=>null;
  assert.ok(await sendOnce(rpc,tx,[{}],"open"));
  assert.equal(tx.count,1);
  assert.equal(sends.length,2);
  assert.deepEqual(sends[0],sends[1]);
});

for(const scenario of ["processed","429","near expiry","cancelled","mismatch","non-ladder"]) {
  test("no extra forward for "+scenario,async()=>{
    const {tx,rpc}=mock();
    let reads=0, signal;
    rpc.sendRawTransaction=async()=>{
      rpc.sent++;
      if (scenario==="mismatch") return "other";
      throw Error("timeout");
    };
    rpc.getBlockHeight=async level=>{
      if (level==="finalized") return 5;
      if (reads && scenario==="cancelled") {
        signal({err:null});
        await new Promise(resolve=>setImmediate(resolve));
      }
      return reads && scenario==="near expiry"?10:5;
    };
    if (scenario==="cancelled") rpc.onSignature=(_,cb)=>{signal=cb;return 4};
    rpc.getSignatureStatuses=async()=>{
      reads++;
      if (reads>=4) return {value:[{confirmationStatus:"confirmed",err:null}]};
      if (scenario==="429") throw Error("429");
      return {value:[scenario==="processed"?{confirmationStatus:"processed",err:null}:null]};
    };
    await sendOnce(rpc,tx,[{}],scenario==="non-ladder"?"swap":"open");
    assert.equal(tx.count,1);
    assert.equal(rpc.sent,1);
  });
}

test("later preflight refusal is not proof that an earlier packet failed",async()=>{
  const {rpc,tx}=mock();
  let reads=0;
  rpc.getBlockHeight=async()=>5;
  rpc.getSignatureStatuses=async()=>({value:[++reads>=4?{confirmationStatus:"confirmed",err:null}:null]});
  rpc.sendRawTransaction=async()=>{
    if (++rpc.sent===1) throw Error("timeout");
    throw Object.assign(Error("refused"),{rejection:"BlockhashNotFound"});
  };
  await sendOnce(rpc,tx,[{}],"open");
  assert.equal(tx.count,1);
  assert.equal(rpc.sent,2);
});

for(const stage of ["close_position","claim_fee","flip"]) test(stage+" retains RPC forwarding after a lost reply",async()=>{
  const {tx,rpc}=mock();
  let options;
  rpc.sendRawTransaction=async(_,o)=>{options=o;throw Error("timeout")};
  rpc.getSignatureStatuses=async()=>({value:[options.maxRetries==null?{confirmationStatus:"confirmed",err:null}:null]});
  assert.ok(await sendOnce(rpc,tx,[{}],stage));
  assert.equal(tx.count,1);
  assert.equal(options.skipPreflight,false);
});

test("a close receipt cannot credit another transaction from the same signer",async()=>{
  const {readReceipt}=await import("../recovery.mjs");
  const wrong={transaction:{signatures:["different"]},meta:{err:null}};
  await assert.rejects(readReceipt({getTransaction:async()=>wrong},"expected",async()=>{}),{sent:true});
});

test("parsed receipt fallback verifies owner, closed accounts and excludes existing WSOL",async()=>{
  const row={mint:"So11111111111111111111111111111111111111112",owner:"owner",uiTokenAmount:{amount:"700"}};
  const rpc={getTransaction:async()=>null,getParsedTransaction:async sig=>({
    transaction:{signatures:[sig],message:{accountKeys:[{pubkey:"owner"},{pubkey:"p"}]}},
    meta:{err:null,preBalances:[10,100],postBalances:[1010,0],preTokenBalances:[row],postTokenBalances:[]}
  })};
  const delta=await proceeds(rpc,"same","owner",["p"]);
  assert.equal(delta.lamports,300n);
});

test("unsupported groups and oversized transactions are never truncated",async()=>{
  const {packCloses}=await import("../recovery.mjs");
  const id=s=>({equals:x=>x===s,toString:()=>s});
  const key={pubkey:id("owner")};
  const list=[{programId:id("compute"),data:[2,0,0,4,0]},
    {programId:id("program"),data:[1],keys:[]},
    {programId:id("TokenkegQfeZyiNwAJbNbGKPFXCWuBvf9Ss623VQ5DA"),data:[9],keys:[key,key,key]}];
  const sdk={PublicKey:{default:{toBase58:()=>""}},
    ComputeBudgetProgram:{programId:"compute",setComputeUnitLimit:()=>({})},
    Transaction:class {add(...instructions){this.instructions=instructions} serialize(){return new Uint8Array(1233)}}};
  const tx={instructions:list};
  assert.equal(packCloses(sdk,[tx,tx],"owner","program"),null);
  const unknown={instructions:[...list,{programId:id("extra")}]};
  assert.equal(packCloses(sdk,[tx,unknown],"owner","program"),null);
});

for (const scenario of ["lost swap packet","quote aged","already observed"]) {
  test(scenario+" uses a single signed payload and respects the quote window", async()=>{
    const {rpc,tx}=mock();
    const raw=[];
    let reads=0;
    rpc.sendRawTransaction=async(bytes,options)=>{
      raw.push([Buffer.from(bytes),options]);
      throw Error("GOAWAY");
    };
    rpc.getBlockHeight=async level=>level==="finalized" && reads>3?11:5;
    rpc.getSignatureStatuses=async()=>{
      if (++reads>=4) return {value:[{confirmationStatus:"confirmed",err:null}]};
      return {value:[scenario==="already observed"?{confirmationStatus:"processed",err:null}:null]};
    };
    const start=Date.now()-(scenario==="quote aged"?14300:0);
    await sendOnce(rpc,tx,[{}],"swap",false,null,[],start);
    assert.equal(tx.count,1);
    assert.equal(raw.length,scenario==="lost swap packet"?2:1);
    if(raw.length===2) assert.deepEqual(raw[0],raw[1]);
    assert.equal(raw[0][1].skipPreflight,false);
    assert.equal(raw[0][1].maxRetries,undefined);
  });
}
test("quote expired while fetching blockhash leaves swap unsigned",async()=>{
  const {rpc,tx}=mock();
  await assert.rejects(sendOnce(rpc,tx,[{}],"swap",false,null,[],Date.now()-16000),/Stale quote/);
  assert.equal(tx.count,0);
  assert.equal(rpc.sent,0);
});

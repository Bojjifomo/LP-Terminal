import test from "node:test";
import assert from "node:assert/strict";
import {createRequire} from "node:module";
import {readFileSync, mkdtempSync, writeFileSync, rmSync} from "node:fs";
import {tmpdir} from "node:os";
import {join} from "node:path";
import {evmSnapshot,retryOnce,solanaSnapshot} from "../../preflight.mjs";
import {broadcast, limit, minimum} from "../safety.mjs";
import {sendOnce} from "../../../../dlmm_terminal/executor/safety.mjs";

const root=new URL("../../../../",import.meta.url);
const shared=new URL("../safety.mjs",import.meta.url);
const token="0x"+"ab".repeat(20), owner="0x"+"cd".repeat(20), stranger="0x"+"ef".repeat(20);
for(const dir of ["lp_terminal/executors/evm/","elysium_terminal/executor/","lp_terminal/executors/evm/rh/"]) {
  const base=new URL(dir,root);
  const source=name=>readFileSync(new URL(name+".mjs",base),"utf8");
  const lib=await import(new URL("lib.mjs",base));
  test(dir+" uses canonical limits, receipt and tick guards",()=>{
    for(const name of ["lib","reenter","open_ladder","swap"]) {
      const path=source(name).match(/from\s+["']([^"']*safety\.mjs)["']/)?.[1];
      assert.ok(path,name);
      assert.equal(new URL(path,base).href,shared.href);
    }
    assert.match(source("lib"),/await broadcast\(signer,/);
    assert.match(source("lib"),/await receipt\(tx,/);
    assert.match(source("lib")+source("swap"),/\bminimum\([^)]*maxLossPct\)/);
    assert.match(source("open_ladder"),/checkTick\(s0.tick,/);
    assert.match(source("reenter"),/checkTick\(c.positions\[0\].referenceTick,/);
    assert.match(source("reenter"),/status:\s*"partial",sent:true,requiresAttention:true,stage:"swap"/);
    assert.match(source("reenter"),/const tokOut = c.received\[token\] \|\| 0n/);
    assert.match(source("reenter"),/sellToken\(\{[^}]*amount: tokOut,/);
    assert.match(source("close"),/receivedFromLogs\(r.logs,/);
    assert.doesNotMatch(source("lib"),/\.sendTransaction\(/);
  });
  test(dir+" isolates net receipt deltas including mixed-case tokens",()=>{
    const {ethers}=createRequire(new URL("lib.mjs",base))("ethers");
    const topic=ethers.id("Transfer(address,address,uint256)");
    const addr=a=>"0x"+a.slice(2).padStart(64,"0");
    const transfer=(from,to,data)=>({address:token,topics:[topic,addr(from),addr(to)],data});
    const big=10n**30n;
    const result=lib.receivedFromLogs([transfer(stranger,owner,big),transfer(owner,stranger,7n),
      transfer(owner,owner,5n),transfer(stranger,stranger,9n)],owner,[token.toUpperCase()]);
    assert.equal(result[token],big-7n);
    assert.equal(lib.receivedFromLogs([],owner,[token])[token],0n);
  });
  test(dir+" preserves submitted hash and attention on ambiguous failure",()=>{
    let text="";
    const write=process.stdout.write;
    try {
      process.stdout.write=chunk=>{text+=chunk;return true;};
      lib.fail({sent:true,hash:"fixture"},{stage:"close"});
    } finally {process.stdout.write=write;}
    const result=JSON.parse(text);
    assert.deepEqual([result.ok,result.sent,result.requiresAttention,result.hash,result.stage],
      [false,true,true,"fixture","close"]);
  });
}
test("shared slippage ceiling and integer outputs",()=>{
  assert.equal(limit(5),500n);
  for(const bad of [0,-1,NaN,Infinity,5.01]) assert.throws(()=>limit(bad));
  assert.equal(minimum(10000n,true,1n<<96n,0,5),9500n);
});
test("read-only EVM probes pin the price to the timestamped block",async()=>{
  for(const [chain,pool] of [[4663,"0x"+"ab".repeat(32)],[56,token],[99901,token]]) {
    const transport=async (_,init)=>{
      const {method,params}=JSON.parse(init.body);
      if(method==="eth_call") {
        assert.equal(params[1],"0x2");
        assert.equal(params[0].to,chain===4663?owner:token);
      }
      const result={eth_chainId:chain,eth_getBlockByNumber:{timestamp:"0x64",number:"0x2"},
        eth_call:"0x"+"1".padStart(64,"0")+"0".repeat(192)}[method];
      assert.ok(result);
      return {json:async()=>({id:1,result})};
    };
    assert.deepEqual(await evmSnapshot("",chain,owner,pool,transport),{timestamp:100,tick:0});
  }
});
test("degraded RPC and wrong network stop before price lookup",async()=>{
  for(const reply of [{id:1,error:{code:429}},{id:1,result:99}])
    await assert.rejects(evmSnapshot("",56,owner,token,async()=>({json:async()=>reply})),/429|Wrong network/);
});
test("expired build blocks both signers before first signature",async()=>{
  const dir=mkdtempSync(join(tmpdir(),"lp-gate-"));
  const file=join(dir,"trace");
  writeFileSync(file,"");
  const old={...process.env};
  try {
    process.env.LP_EXEC_TRACE=file;
    process.env.LP_SIGN_DEADLINE_MS="1";
    let calls=0;
    const sign=()=>calls++;
    await assert.rejects(broadcast({populateTransaction:async()=>({}),signTransaction:sign}),/expired/);
    await assert.rejects(sendOnce({getLatestBlockhash:async()=>({})},{sign},[{}],"close"),/expired/);
    process.env.LP_SIGN_DEADLINE_MS=String(Date.now()+60000);
    writeFileSync(file+".tripped","");
    await assert.rejects(broadcast({populateTransaction:async()=>({}),signTransaction:sign}),/expired/);
    assert.equal(readFileSync(file+".expired","utf8"),"circuit");
    assert.equal(calls,0);
  } finally {
    for(const key of ["LP_EXEC_TRACE","LP_SIGN_DEADLINE_MS"])
      if(old[key]===undefined) delete process.env[key]; else process.env[key]=old[key];
    rmSync(dir,{recursive:true,force:true});
  }
});

test("DLMM snapshot uses confirmed slot time and accepts zero bin, never missing bin",async()=>{
  const connection={getSlot:async level=>{assert.equal(level,"confirmed");return 7;},
    getBlockTime:async slot=>{assert.equal(slot,7);return 100;}};
  const pair=id=>async()=>({lbPair:{binStep:25},getActiveBin:async()=>({binId:id})});
  assert.deepEqual(await solanaSnapshot(connection,pair(0)),{timestamp:100,activeBin:0});
  await assert.rejects(solanaSnapshot(connection,pair(undefined)),/Invalid bin/);
});

test("DLMM snapshot reads the chain clock when the newest slot has no block time yet",async()=>{
  const data=Buffer.alloc(40); data.writeBigInt64LE(123n,32);
  const pair=async()=>({lbPair:{binStep:25},getActiveBin:async()=>({binId:3})});
  const on=(getBlockTime,account={data})=>({getSlot:async()=>7,getBlockTime,getAccountInfo:async(key,level)=>{assert.deepEqual([key,level],["clock","confirmed"]);return account;}});
  for(const none of [async()=>null,async()=>{throw Error("Block not available for slot 7");}])
    assert.deepEqual(await solanaSnapshot(on(none),pair,"clock"),{timestamp:123,activeBin:3});
  await assert.rejects(solanaSnapshot(on(async()=>null,null),pair,"clock"),{detail:"time"});
  await assert.rejects(solanaSnapshot(on(async()=>{throw Error("429 Too Many Requests");}),pair,"clock"),/429/);
});

test("a read-only probe tries a dropped connection once more, and never a refusal, limit or timeout",async()=>{
  const run=async errors=>{let calls=0; const {read,why}=retryOnce(async()=>{const e=errors[calls++]; if(e) throw e; return "ok";},0);
    return [await read("u",{}).catch(()=>"failed"),calls,why()];};
  const auth=Object.assign(Error("RPC unavailable"),{detail:"auth"}), slow=Object.assign(Error("x"),{name:"TimeoutError"});
  assert.deepEqual((await run([TypeError("fetch failed")])).slice(0,2),["ok",2]);
  assert.deepEqual(await run([TypeError("a"),TypeError("b"),TypeError("c")]),["failed",2,"network"]);
  assert.deepEqual(await run([auth]),["failed",1,"auth"]);
  assert.deepEqual(await run([slow]),["failed",1,"timeout"]);
  assert.deepEqual((await run([Error("429")])).slice(0,2),["failed",1]);
});

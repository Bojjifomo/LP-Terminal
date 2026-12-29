// A wide position closes in 3 transactions. One that failed before sending is tried again, a sent one never.
// The real close_position.mjs, safety.mjs and recovery.mjs, local doubles only.
import assert from "node:assert/strict";
import test from "node:test";
import {mkdtempSync, mkdirSync, copyFileSync, writeFileSync, readFileSync, rmSync} from "node:fs";
import {tmpdir} from "node:os";
import {join} from "node:path";
import {spawnSync} from "node:child_process";

// sims: the simulation answers in order, "ok" once they run out. lost: the number of the send that never shows up.
// receipt: false makes every receipt unreadable. late: the entry gate has passed.
function run({sims=[],lost=0,receipt=true,late=false}={}) {
  const root=mkdtempSync(join(tmpdir(),"lp-close-"));
  const dir=join(root,"executors","solana");
  const stub=(name,body)=>{
    mkdirSync(join(dir,"node_modules",name),{recursive:true});
    writeFileSync(join(dir,"node_modules",name,"index.js"),body);
  };
  try {
    mkdirSync(dir,{recursive:true});
    for (const name of ["close_position","safety","recovery","../trace"])
      copyFileSync(new URL("../"+name+".mjs",import.meta.url),join(dir,name+".mjs"));
    writeFileSync(join(dir,"keys.mjs"),'export const loadSigner=()=>({publicKey:"owner"});');
    writeFileSync(join(dir,"rpc.mjs"),`import {appendFileSync} from "node:fs";
      const sims=${JSON.stringify(sims)}; let n=0, sends=0;
      export const rpcStats=()=>({}); export const trackedSend=send=>send();
      export const connectionFor=()=>({
        getLatestBlockhash:async()=>({blockhash:"b",lastValidBlockHeight:100}),
        getBlockHeight:async level=>sends===${lost} && level==="finalized" ? 101 : 50,
        simulateTransaction:async()=>{
          const s=sims[n++] ?? "ok";
          if (s==="down") throw Error("fetch failed secret-url");
          return {value:{err:s==="ok"?null:s}};
        },
        sendRawTransaction:async()=>{sends++; appendFileSync("sends","x"); throw Error("timeout");},
        onSignature:()=>{throw Error("no websocket")},
        getSignatureStatuses:async()=>({value:[sends===${lost}?null:{confirmationStatus:"confirmed",err:null}]}),
        getTransaction:async sig=>${receipt} && sends!==${lost} ? {transaction:{signatures:[sig],message:{accountKeys:["owner","p"]}},
          meta:{err:null,preBalances:[100,5],postBalances:[1100,0]}} : ${receipt} ? null : {transaction:{signatures:["other"]}}
      });`);
    stub("bn.js","module.exports=class BN {};");
    stub("@solana/web3.js",`module.exports={PublicKey:class{},Keypair:{},Connection:class{},
      VersionedTransaction:{deserialize:()=>({})},ComputeBudgetProgram:{programId:"c",setComputeUnitPrice:()=>({keys:[]})}};`);
    stub("@meteora-ag/dlmm",`let i=0;
      const tx=()=>({instructions:[],sign(){this.signature=new Uint8Array(64).fill(++i)},serialize:()=>new Uint8Array([1])});
      module.exports={create:async()=>({getPosition:async()=>({publicKey:"p",positionData:{lowerBinId:0,upperBinId:174}}),
        removeLiquidity:async()=>[tx(),tx(),tx()]})};`);
    writeFileSync(join(dir,"sends"),""); writeFileSync(join(dir,"events"),"");
    const res=spawnSync(process.execPath,[join(dir,"close_position.mjs"),"--pool","pool","--position","p"],{cwd:dir,encoding:"utf8",timeout:30000,
      env:{PATH:process.env.PATH,LP_OFFLINE:"1",LP_PRACTICE_MODE:"true",SOLANA_RPC_URL:"fixture",LP_EXEC_TRACE:join(dir,"events"),
        LP_SIGN_DEADLINE_MS:String(Date.now()+(late?-1000:60000))}});
    return {data:JSON.parse(res.stdout.trim().split("\n").at(-1)),raw:res.stdout,sends:readFileSync(join(dir,"sends"),"utf8").length,
      events:readFileSync(join(dir,"events"),"utf8").trim().split("\n").filter(Boolean).map(JSON.parse)};
  } finally {rmSync(root,{recursive:true,force:true});}
}
const REFUSED={InstructionError:[1,{Custom:6002}]};

test("three transactions close the position once each",()=>{
  const r=run();
  assert.deepEqual([r.data.ok,r.data.signatures.length,r.sends,r.data.lamports],[true,3,3,"3000"]);
});
for (const [name,fail] of Object.entries({"an RPC behind":"BlockhashNotFound","a refused simulation":REFUSED,"a dropped line":"down"}))
  test("the last transaction goes in after "+name,()=>{
    const r=run({sims:["ok","ok",fail]});
    assert.deepEqual([r.data.ok,r.data.signatures.length,r.sends],[true,3,3]);
    assert.equal(r.events.filter(e=>e.confirmed).length,3);
  });
test("three refusals end it, what was sent is named and so is the reason",()=>{
  const r=run({sims:["ok","ok","down","down","down"]});
  assert.deepEqual([r.data.ok,r.data.sent,r.data.requiresAttention,r.data.signatures.length,r.sends],[false,true,true,2,2]);
  assert.match(r.data.error,/RPC belum siap/);
  assert.ok(!r.raw.includes("secret"));
});
test("a first transaction that never went out stays unsent",()=>{
  const r=run({sims:[REFUSED,REFUSED,REFUSED]});
  assert.deepEqual([r.data.sent,r.data.retryable,r.data.status,r.sends,r.events.length],[false,true,"simulation_failed",0,0]);
});
test("past the entry gate nothing is tried again",()=>{
  const r=run({late:true});
  assert.deepEqual([r.data.sent,r.data.status,r.sends],[false,"expired",0]);
});
test("a sent transaction without an answer is never signed again",()=>{
  const r=run({lost:2});
  assert.deepEqual([r.data.ok,r.data.sent,r.data.requiresAttention],[false,true,true]);
  assert.equal(new Set(r.events.map(e=>e.hash)).size,2);
});
test("an unreadable receipt is never signed again",()=>{
  const r=run({receipt:false});
  assert.deepEqual([r.data.ok,r.data.sent,r.sends],[false,true,1]);
});

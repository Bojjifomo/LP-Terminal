// A slice is signed again only when the first one provably can never land. Local doubles only.
import assert from "node:assert/strict";
import test from "node:test";
import {mkdtempSync, mkdirSync, copyFileSync, writeFileSync, readFileSync, rmSync} from "node:fs";
import {tmpdir} from "node:os";
import {join} from "node:path";
import {spawn} from "node:child_process";
import {sliceFate} from "../recovery.mjs";
import {settleSlice} from "../safety.mjs";

function chain(patch={}) {
  const asked=[];
  return {asked,
    getEpochInfo:async()=>({blockHeight:200,absoluteSlot:900}),
    getSignatureStatuses:async()=>({value:[null]}),
    getAccountInfoAndContext:async(_,config)=>{asked.push(config);return {context:{slot:901},value:null};},
    ...patch};
}
async function fate(patch,item={}) {
  let t=0;
  const rpc=chain(patch);
  const result=await sliceFate(rpc,{sig:"s",lastValidBlockHeight:100,position:"p",funded:async()=>false,...item},
    {wait:async ms=>{t+=ms},now:()=>t,limit:40000});
  return {...result,asked:rpc.asked,waited:t};
}
test("expired, no status and no account at a finalized slot after expiry is dropped",async()=>{
  const r=await fate();
  assert.equal(r.state,"dropped");
  assert.deepEqual(r.asked,[{commitment:"finalized",minContextSlot:900}]);
});
test("waits for the finalized chain to pass the last valid block with a margin",async()=>{
  let height=90;
  const r=await fate({getEpochInfo:async()=>({blockHeight:height+=10,absoluteSlot:900})});
  assert.equal(r.state,"dropped");
  assert.equal(height,140);
});
const down=async()=>{throw Error("429")};
for (const [name,patch] of Object.entries({
  "blockhash still valid":{getEpochInfo:async()=>({blockHeight:132,absoluteSlot:900})},
  "height unavailable":{getEpochInfo:down},
  "malformed height":{getEpochInfo:async()=>({})},
  "history unavailable":{getSignatureStatuses:down},
  "malformed status":{getSignatureStatuses:async()=>({value:[]})},
  "only processed":{getSignatureStatuses:async()=>({value:[{confirmationStatus:"processed",err:null}]})},
  "failure not finalized":{getSignatureStatuses:async()=>({value:[{confirmationStatus:"confirmed",err:{}}]})},
  "account read fails":{getAccountInfoAndContext:down},
  "replica behind":{getAccountInfoAndContext:async()=>({context:{slot:899},value:null})},
  "malformed account":{getAccountInfoAndContext:async()=>({context:{slot:901}})},
  "account exists unverified":{getAccountInfoAndContext:async()=>({context:{slot:901},value:{}})},
  "no such method":{getEpochInfo:undefined},
})) test("never dropped: "+name,async()=>assert.equal((await fate(patch)).state,"unknown"));
test("no expiry or signature proves nothing",async()=>{
  assert.equal((await fate({}, {lastValidBlockHeight:undefined})).state,"unknown");
  assert.equal((await fate({}, {sig:undefined})).state,"unknown");
});
test("late landing and funded account count as landed, a finalized failure as reverted",async()=>{
  assert.equal((await fate({getSignatureStatuses:async()=>({value:[{confirmationStatus:"confirmed",err:null}]})})).state,"landed");
  assert.equal((await fate({getAccountInfoAndContext:async()=>({context:{slot:901},value:{}})},{funded:async()=>true})).state,"landed");
  assert.equal((await fate({getSignatureStatuses:async()=>({value:[{confirmationStatus:"finalized",err:{x:1}}]})})).state,"reverted");
});
test("other failures are never settled as dropped",async()=>{
  const slice={number:1,count:1,last:true,probe:async()=>false};
  const base={status:"confirmation_unknown",signature:"s",lastValidBlockHeight:100,delivery:{result:"no_ack"}};
  assert.equal(await settleSlice(chain(),base,"p",slice),"dropped");
  for (const e of [{...base,status:"reverted"},{...base,status:"rejected"},{...base,status:undefined},
      {...base,delivery:{result:"mismatch"}},{...base,signature:undefined}])
    assert.equal(await settleSlice(chain(),e,"p",slice),"unknown");
  assert.equal(await settleSlice(chain(),base,"p",{...slice,probe:undefined}),"unknown"); // several transactions
});

// The real open_ladder.mjs, with a chain that drops chosen sends (numbered from 1).
async function ladder(env) {
  const root=mkdtempSync(join(tmpdir(),"lp-resend-"));
  const dir=join(root,"lp_terminal","executors","solana");
  const stub=(name,body)=>{mkdirSync(join(dir,"node_modules",name),{recursive:true});writeFileSync(join(dir,"node_modules",name,"index.js"),body);};
  try {
    mkdirSync(dir,{recursive:true});
    for (const name of ["open_ladder","safety","ladder","recovery","../trace"])
      copyFileSync(new URL("../"+name+".mjs",import.meta.url),join(dir,name+".mjs"));
    writeFileSync(join(dir,"keys.mjs"),'export const loadSigner=()=>({publicKey:"owner"});');
    writeFileSync(join(dir,"rpc.mjs"),`
      import {appendFileSync} from "node:fs";
      const drops=(process.env.DROPS||"").split(",").map(Number), scene=process.env.SCENE;
      let n=0;
      const gone=()=>drops.includes(n);
      export const trackedSend=send=>send();
      export const rpcStats=()=>({});
      export const withReadConnection=()=>{throw Error("unexpected read")};
      export const tradeConnection=()=>({
        getLatestBlockhash:async()=>({blockhash:"mock",lastValidBlockHeight:100}),
        getBalance:async()=>50000000000,
        getBlockHeight:async level=>level==="finalized" && gone() ? 101 : 50,
        simulateTransaction:async()=>({value:{err:null}}),
        sendRawTransaction:async raw=>{
          n++; globalThis.sent=n;
          appendFileSync(process.env.SENDS,JSON.stringify([...raw])+"\\n");
          throw Error("timeout");
        },
        getSignatureStatuses:async()=>({value:[gone()?null:{confirmationStatus:"confirmed",err:null}]}),
        getAccountInfo:async()=>null,
        getEpochInfo:async()=>({blockHeight:200,absoluteSlot:900}),
        getAccountInfoAndContext:async()=>({context:{slot:901},value:scene==="exists"?{}:null})
      });
    `);
    stub("bn.js","module.exports=class BN {constructor(v){this.v=v}};");
    stub("@solana/web3.js",`
      let k=0;
      module.exports={PublicKey:class {},
        Keypair:{generate:()=>{const id="position"+(++k);return {publicKey:{toBase58:()=>id}}}},
        VersionedTransaction:{deserialize:()=>({})},
        ComputeBudgetProgram:{programId:"compute",setComputeUnitPrice:()=>({})}};
    `);
    stub("@meteora-ag/dlmm",`
      let i=0, reads=0;
      const tx=(key,v)=>({instructions:[],compileMessage:()=>({header:{numRequiredSignatures:key?1:0},
          accountKeys:key?[{equals:value=>value===key}]:[]}),
        sign(){this.signature=new Uint8Array(64).fill(++i)},
        serialize(){return new Uint8Array([i,Math.round(Number(v)/1e8)])}});
      module.exports={StrategyType:{Spot:0},create:async()=>({
        lbPair:{binStep:100,tokenXMint:{toBase58:()=>"token"},
          tokenYMint:{toBase58:()=>"So11111111111111111111111111111111111111112"}},
        getActiveBin:async()=>({binId:process.env.SCENE==="moved" && globalThis.sent>=2?-40:process.env.SCENE==="up" && globalThis.sent>=1?25:process.env.SCENE==="early" && ++reads>1?25:5}),refetchStates:async()=>{},
        initializePositionAndAddLiquidityByStrategy:async p=>tx(p.positionPubKey,p.totalYAmount.v),
        createExtendedEmptyPosition:async(a,b,key)=>tx(key,0),
        addLiquidityByStrategyChunkable:async p=>[tx(null,p.totalYAmount.v)]
      })};
    `);
    const trace=join(root,"events"), sends=join(root,"sends");
    writeFileSync(trace,""); writeFileSync(sends,"");
    const args=[join(dir,"open_ladder.mjs"),"--pool","pool","--sol","12","--slices","3","--bottom","20"];
    const child=spawn(process.execPath,args,{cwd:dir,env:{PATH:process.env.PATH,LP_OFFLINE:"1",LP_PRACTICE_MODE:"true",
      SENDS:sends,LP_EXEC_TRACE:trace,...env}});
    let text="", errors="";
    child.stdout.on("data",d=>text+=d); child.stderr.on("data",d=>errors+=d);
    const code=await new Promise(done=>child.on("close",done));
    const rows=file=>readFileSync(file,"utf8").trim().split("\n").filter(Boolean).map(x=>JSON.parse(x));
    assert.ok(text,errors);
    return {code,data:JSON.parse(text.trim().split("\n").at(-1)),sends:rows(sends),events:rows(trace)};
  } finally { rmSync(root,{recursive:true,force:true}); }
}
test("ladder",{concurrency:true},async t=>{
  await Promise.all([
    t.test("the dropped second slice is signed again and the ladder completes",async()=>{
      const {code,data,sends,events}=await ladder({DROPS:"2"});
      assert.equal(code,0);
      assert.equal(data.ok,true);
      assert.deepEqual(sends.map(s=>s[1]),[20,40,40,60]);          // 2, 4, 4 again, 6 SOL
      assert.equal(new Set(sends.map(s=>s[0])).size,4);            // a new signature, not old bytes
      assert.deepEqual(data.results.map(r=>r.ok),[true,true,true]);
      assert.deepEqual(data.results.map(r=>r.dropped?.length||0),[0,1,0]);
      assert.equal(data.results[1].error,undefined);
      assert.equal(events.filter(e=>e.confirmed).length,3);
      const [first,again]=events.filter(e=>e.slice===2 && !e.confirmed);
      const gone=events.filter(e=>e.outcome);
      assert.deepEqual(gone.map(e=>[e.hash,e.stage,e.outcome,e.confirmed]),[[first.hash,"open","expired",false]]);
      assert.ok(events.indexOf(gone[0])<events.indexOf(again));   // evidence is on disk before the new signature
    }),
    t.test("an unproven slice still stops everything",async()=>{
      // The account read never proves absence. The run must keep waiting, so stop it at the first answer.
      const rpc=chain({getAccountInfoAndContext:async()=>({context:{slot:901},value:{}})});
      const e={status:"confirmation_unknown",signature:"s",lastValidBlockHeight:100,delivery:{result:"no_ack"}};
      let now=0;
      assert.equal(await settleSlice(rpc,e,"p",{number:2,count:3,last:true,probe:async()=>false},
        {wait:async ms=>{now+=ms},now:()=>now}),"unknown");
    }),
    t.test("no resend after the price left the range",async()=>{
      const {data,sends}=await ladder({DROPS:"2",SCENE:"moved"});
      assert.equal(sends.length,2);
      assert.equal(data.ok,false);
      assert.equal(data.status,"partial");
      assert.deepEqual(data.failedSlices.map(s=>s.slice),[2,3]);
      assert.equal(data.results[1].signature,undefined);
    }),
    t.test("a price that runs after the first slice does not leave half a ladder",async()=>{
      const {data,sends}=await ladder({SCENE:"up"});
      assert.equal(data.ok,true,JSON.stringify(data));
      assert.equal(sends.length,3);
    }),
    t.test("a price that runs before the first slice still stops everything",async()=>{
      const {data,sends}=await ladder({SCENE:"early"});
      assert.deepEqual([data.ok,data.sent,data.status,sends.length],[false,false,"price_moved",0]);
    }),
    t.test("two resends per ladder at most",async()=>{
      const {data,sends}=await ladder({DROPS:"1,2,3"});
      assert.equal(sends.length,3);
      assert.equal(data.ok,false);
      assert.equal(data.requiresAttention,true);
      assert.equal(data.sent,true);
      assert.equal(data.status,"expired");                         // nothing is in, so not "partial"
      assert.equal(data.failedSlices.length,3);
    }),
  ]);
});

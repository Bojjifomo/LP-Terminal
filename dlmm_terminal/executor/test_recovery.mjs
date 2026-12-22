// Actual CLI entrypoints in a temporary directory with local SDK doubles only.
import assert from "node:assert/strict";
import test from "node:test";
import {mkdtempSync, mkdirSync, copyFileSync, writeFileSync, readFileSync, rmSync} from "node:fs";
import {tmpdir} from "node:os";
import {join} from "node:path";
import {spawnSync} from "node:child_process";
import {readReceipt, rentFor, reopenBudget, simulateSigned, unsent, rawFloor, fundedPosition} from "./recovery.mjs";

test("lagging receipts retry reads only",async()=>{
  let calls=0;
  const data={transaction:{signatures:["id"]},meta:{err:null}};
  const connection={getTransaction:async()=>{if(++calls===1) throw Error("429");return calls===2?null:data;}};
  assert.equal(await readReceipt(connection,"id",async()=>{}),data);
  assert.equal(calls,3);
});
test("missing receipt is not a pre-send failure",async()=>{
  await assert.rejects(readReceipt({getTransaction:async()=>null},"id",async()=>{}),{sent:true});
});
test("rent is per new slice including extended bins",()=>{
  const slices=[{width:70},{width:80}];
  assert.equal(rentFor(slices),89800000n);
  assert.ok(reopenBudget(200000000n,9000000000n,slices)<110200000n);
  assert.ok(reopenBudget(200000000n,100000000n,slices)<0n);
});
test("simulation validates the actual signed message",async()=>{
  const rpc={simulateTransaction:async(tx,opts)=>{
    assert.equal(tx,5);assert.equal(opts.sigVerify,true);
    return {value:{err:{InstructionError:[1,{Custom:6017}]}}};
  }};
  await assert.rejects(simulateSigned(rpc,4,n=>n+1),e=>unsent(e,"open").error.includes("6017"));
});

function run(scenario,script="open_ladder",slices=1){
  const root=mkdtempSync(join(tmpdir(),"lp-dlmm-"));
  const dir=join(root,"dlmm_terminal","executor");
  const trace=join(root,"events");
  function stub(name,body){
    const path=join(dir,"node_modules",name);
    mkdirSync(path,{recursive:true});
    writeFileSync(join(path,"index.js"),body);
  }
  try {
    mkdirSync(dir,{recursive:true});
    mkdirSync(join(root,"lp_terminal","executors"),{recursive:true});
    for(const name of ["open_ladder","safety","ladder","close_position","claim_fee","flip_bidask","reenter","recovery","../../lp_terminal/executors/trace"])
      copyFileSync(new URL(name+".mjs",import.meta.url),join(dir,name+".mjs"));
    writeFileSync(join(dir,"keys.mjs"),'export const loadSigner=()=>({publicKey:"owner"});');
    writeFileSync(join(dir,"swap.mjs"),`
      export async function sellToSol(mint,amount,opts) {
        const scene=process.env.TEST_SCENE;
        if (!scene.startsWith("group-token") || scene==="group-token-no-route") return {ok:false};
        if(opts.dry) return {ok:amount==="300"};
        if(amount!=="310") throw Error("must use the receipt, not preview or wallet");
        if(scene==="group-token-unknown")
          throw Object.assign(Error("GOAWAY"),{sent:true,signature:"a".repeat(88),
            delivery:{result:"no_ack",forwards:1}});
        return {ok:true,netLamports:"100000000",signature:"a".repeat(88)};
      }
    `);
    writeFileSync(join(dir,"rpc.mjs"),`
      import {appendFileSync} from "node:fs";
      const scene=process.env.TEST_SCENE;
      const batch=scene.startsWith("group") && /reenter|flip_bidask/.test(process.argv[1]);
      let n=0,reads=0;
      export const trackedSend=send=>send();
      export const rpcStats=()=>({});
      export const connectionFor=()=>({
        getLatestBlockhash:async()=>({blockhash:"mock",lastValidBlockHeight:100}),
        getBalance:async()=>scene.startsWith("group") || ["instar","sdk","recent","delayed","position"].includes(scene)?55480000000:scene==="poor"?0:2000000000,
        getBlockHeight:async level=>(scene==="stale" && reads) || (scene==="group-unknown" && level==="finalized") ? 101 : 50,
        simulateTransaction:async(_,opts)=>{
          if(scene==="stale") reads++;
          const accounts=opts?.accounts?.addresses.map(id=>scene==="group-open" && id==="r"?{lamports:42}:null);
          return {value:{accounts,err:scene==="reject" || scene==="group-reject" || (scene==="part"&&n>0)
            ? {InstructionError:[1,{Custom:6002}]} : null}};
        },
        sendRawTransaction:async()=>{
          appendFileSync(process.env.TEST_SENDS,"x");
          n++; reads=0;
          throw Error("timeout");
        },
        onSignature:(signature,callback,level)=>{
          if(scene==="sdk" && signature && level==="confirmed") {
            setTimeout(()=>callback({err:null}),30);
            return 1;
          }
          throw Error("No websocket");
        },
        getAccountInfo:async key=>scene==="position" ? {owner:{equals:id=>id==="program"},executable:false,data:key.range} : null,
        getSignatureStatuses:async(_,opts)=>{
          if (scene==="position") throw Error("Unavailable");
          if (scene==="sdk" || (scene==="recent" && opts?.searchTransactionHistory))
            throw Error("History unavailable");
          const missing=scene==="delayed" && n===1 && ++reads<4 ||
            batch && (scene==="group-unknown" || (scene==="group-drop" && n===1));
          return {value:[missing?null:{confirmationStatus:"confirmed",err:null}]};
        },
        getTransaction:async sig=>scene==="delayed" ? {transaction:{signatures:[sig]},meta:null} :
          batch && scene!=="group-unknown" && !(scene==="group-drop" && n===1) ?
          {transaction:{signatures:[sig],message:{accountKeys:["owner","p","q","r"]}},
           meta:{err:null,preBalances:[300,123,123,123],
             postTokenBalances:scene.startsWith("group-token")?[{owner:"owner",mint:"token",uiTokenAmount:{amount:"310"}}]:[],
             postBalances:[12000000300,0,0,scene==="group-residual"?123:0]}} :
          /close_position|claim_fee/.test(process.argv[1]) ?
          {transaction:{signatures:[sig],message:{accountKeys:["owner","p"]}},
           meta:{err:null,preBalances:[100,123],postBalances:[1000000100,0]}} : null
      });
      export const tradeConnection=connectionFor;
      export const withReadConnection=()=>{throw Error("unexpected read")};
    `);
    stub("bn.js","module.exports=class BN {};");
    stub("@solana/web3.js",`
      module.exports={
        PublicKey:class {static default={toBase58:()=>"placeholder"}},
        Transaction:class {
          add(...ixs){this.instructions=ixs;return this}
          sign(){this.signature=new Uint8Array(64).fill(77)}
          serialize(){return new Uint8Array(1100)}
        },
        Keypair:{generate:()=>({publicKey:{toBase58:()=>"position"}})},
        VersionedTransaction:{deserialize:()=>({})},
        ComputeBudgetProgram:{programId:"compute",setComputeUnitLimit:()=>({}),setComputeUnitPrice:()=>({keys:[]})}
      };
    `);
    stub("@meteora-ag/dlmm",`
      let i=0;
      const tx=key=>({instructions:[],compileMessage:()=>({header:{numRequiredSignatures:key?1:0},
          accountKeys:key?[{equals:value=>value===key}]:[]}),
        sign(){this.signature=new Uint8Array(64).fill(++i+(process.argv[1].includes("close_position")?10:0))},
        serialize(){return new Uint8Array([1])}});
      const scene=process.env.TEST_SCENE;
      module.exports={StrategyType:{Spot:0},create:async()=>({
        tokenX:{publicKey:{toBase58:()=>"token"}},tokenY:{publicKey:{toBase58:()=>"So11111111111111111111111111111111111111112"}},
        claimSwapFee:async()=>[tx()],
        lbPair:{binStep:100,tokenXMint:{toBase58:()=>"token"},
          tokenYMint:{toBase58:()=>"So11111111111111111111111111111111111111112"}},
        getActiveBin:async()=>({binId:5,...(scene==="group-token-dust"?{price:"100"}:{})}),refetchStates:async()=>{},
        pubkey:"pair",
        program:{programId:"program",coder:{accounts:{decode:(_,range)=>({
          lowerBinId:range.minBinId,upperBinId:range.maxBinId,liquidityShares:[1n],
          lbPair:{equals:id=>id==="pair"},owner:{equals:id=>id==="owner"}
        })}}},
        initializePositionAndAddLiquidityByStrategy:async({positionPubKey:key,strategy})=>{
          key.range=strategy;
          return tx(key);
        },
        async getPositionsByUserAndLbPair(){
          const pos=await this.getPosition();
          return {userPositions:scene==="missing"?[]:scene.startsWith("group")?
            ["p","q","r"].map(id=>({...pos,publicKey:{toString:()=>id,toBase58:()=>id}})):[pos]};
        },
        getPosition:async()=>({publicKey:"p",positionData:{owner:"owner",
          lowerBinId:0,upperBinId:7,feeX:{isZero:()=>!scene.startsWith("group-token") && !process.argv[1].includes("claim_fee"),
            toString:()=>scene.startsWith("group-token")?"100":"0"},
          feeY:{isZero:()=>true,toString:()=>"0"},totalXAmount:scene==="no-route"?"100.25":"0.00004",totalYAmount:1000000000}}),
        removeLiquidity:async()=>{
          if (!scene.startsWith("group")) return [tx()];
          const id=s=>({equals:x=>x===s,toString:()=>s});
          const key={pubkey:id("owner")};
          return [{instructions:[
            {programId:id("compute"),data:[2,0,0,4,0]},
            {programId:id("program"),data:[1],keys:[]},
            {programId:id("TokenkegQfeZyiNwAJbNbGKPFXCWuBvf9Ss623VQ5DA"),data:[9],keys:[key,key,key]}
          ]}];
        }
      })};
    `);
    writeFileSync(trace,"");
    const incident=scenario.startsWith("group") || ["sdk","recent","delayed","position"].includes(scenario);
    const args=["--pool","pool","--sol",incident?"12":scenario==="instar"?"10":"0.5",
      "--slices",String(slices),"--bottom",incident?"65":scenario==="instar"?"60":"20"];
    if(scenario.startsWith("group")) args.splice(2,2); // reentry uses only confirmed net returns
    if(scenario==="group-match-old") {
      const bi=args.indexOf("--bottom");
      if(bi>=0) args.splice(bi,2);
      args.push("--match-old");
    }
    if(script==="reenter") {
      if (scenario!=="group-exit") args.push("--reopen");
      args.push("--positions",scenario.startsWith("group")?"p,q,r":"p");
    }
    if(script==="flip_bidask") args.push("--positions","p,q,r","--to","bid");
    if(["claim_fee","close_position"].includes(script)) args.push("--position","p");
    const sends=join(root,"sends");
    writeFileSync(sends,"");
    const result=spawnSync(process.execPath,[join(dir,script+".mjs"),...args],{
      cwd:dir,encoding:"utf8",timeout:15000,env:{PATH:process.env.PATH,LP_OFFLINE:"1",
        LP_PRACTICE_MODE:"true",TEST_SCENE:scenario,TEST_SENDS:sends,LP_EXEC_TRACE:trace,SOLANA_RPC_URL:"fixture"}
    });
    const data=JSON.parse(result.stdout.trim().split("\n").at(-1));
    return {data,sends:readFileSync(sends,"utf8").length,
      events:readFileSync(trace,"utf8").trim().split("\n").filter(Boolean).map(JSON.parse)};
  } finally {rmSync(root,{recursive:true,force:true});}
}
test("pre-send rejection needs no review",()=>{
  const {data,sends,events}=run("reject");
  assert.equal(data.status,"simulation_failed");
  assert.equal(data.sent,false);
  assert.equal(sends,0);assert.equal(events.length,0);
});
test("insufficient balance stays unsent",()=>{
  const {data,sends}=run("poor");
  assert.equal(data.status,"insufficient_funds");assert.equal(sends,0);
});
test("timeout with confirmation never resends, complete ladder marked",()=>{
  const {data,sends,events}=run("landed","open_ladder",2);
  assert.equal(data.ok,true);assert.equal(sends,2);
  assert.deepEqual(events.filter(e=>!e.confirmed).map(e=>e.finalOpen),[false,true]);
  assert.equal(events[0].lastValidBlockHeight,100);
});
test("no holes after rejected second slice",()=>{
  const {data,sends}=run("part","open_ladder",3);
  assert.equal(data.status,"partial");assert.equal(sends,1);
  assert.equal(data.failedSlices.length,2);
});
test("unavailable swap route leaves position open",()=>{
  const {data,sends}=run("no-route","reenter");
  assert.match(data.error,/Rute swap/);assert.equal(data.sent,false);assert.equal(sends,0);
});
test("first close rejected stays unsent",()=>{
  const {data,sends}=run("reject","reenter");
  assert.equal(data.status,"simulation_failed");assert.equal(data.sent,false);assert.equal(sends,0);
});
test("reentry confirms both close and reopen once",()=>{
  const {data,sends,events}=run("landed","reenter");
  assert.equal(data.ok,true);assert.equal(data.landedSlices,1);assert.equal(sends,2);
  assert.deepEqual(events.filter(e=>e.confirmed).map(e=>e.stage),["close_position","open"]);
});
test("SDK decimal estimates floor before close without float precision loss",()=>{
  assert.equal(rawFloor("1.23456789012345678901e+20"),123456789012345678901n);
  assert.equal(rawFloor("9.99e-8"),0n);
  assert.equal(rawFloor("340.75"),340n);
  assert.throws(()=>rawFloor("NaN"));
});
test("missing position never begins reentry",()=>{
  const {data,sends}=run("missing","reenter");
  assert.equal(data.sent,false);assert.equal(sends,0);
});

test("10 SOL 100bp ladder, 3 slices to -60%, one submission per slice",()=>{
  const {data,sends,events}=run("instar","open_ladder",3);
  assert.equal(data.ok,true);
  assert.equal(sends,3);
  assert.equal(data.results.reduce((n,r)=>n+Math.round(r.sol*1e9),0),10000000000);
  assert.deepEqual(events.filter(e=>!e.confirmed).map(e=>e.finalOpen),[false,false,true]);
});

for (const scene of ["sdk","recent","delayed","position"]) test("12 SOL ladder to -65%, lost reply and "+scene+" confirmation",()=>{
  const {data,sends,events}=run(scene,"open_ladder",3);
  assert.equal(sends,3);
  assert.equal(data.ok,true);
  assert.deepEqual(data.results.map(r=>r.sol),[2,4,6]);
  assert.deepEqual(events.filter(e=>!e.confirmed).map(e=>e.finalOpen),[false,false,true]);
  const confirmations=events.filter(e=>e.confirmed);
  assert.equal(new Set(confirmations.map(e=>e.hash)).size,3);
  assert.deepEqual(confirmations.map(e=>e.slice),[1,2,3]);
  assert.ok(confirmations.every(e=>e.via===({recent:"status",delayed:"status"}[scene]||scene)));
});

test("position evidence requires a funded DLMM account with the exact owner, pair and bins",async()=>{
  const key=value=>({equals:other=>value===other});
  const valid={owner:key("owner"),lbPair:key("pool"),lowerBinId:-5,upperBinId:-4,liquidityShares:[0n,7n]};
  let account={owner:key("program"),executable:false,data:valid};
  const connection={getAccountInfo:async (address,commitment)=>{
    assert.equal(address,"fresh");assert.equal(commitment,"confirmed");return account;
  }};
  const dlmm={pubkey:"pool",program:{programId:"program",coder:{accounts:{decode:(name,data)=>{
    assert.equal(name,"positionV2");return data;
  }}}}};
  const check=()=>fundedPosition(connection,dlmm,"fresh","owner",{lo:-5,hi:-4,width:2});
  assert.equal(await check(),true);
  for(const patch of [{owner:key("other")},{lbPair:key("wrong")},{lowerBinId:-6},
      {upperBinId:-3},{liquidityShares:[0n,0n,7n]}]) {
    account.data={...valid,...patch};
    assert.equal(await check(),false);
  }
  account={...account,owner:key("other"),data:valid};
  assert.equal(await check(),false);
  account=null;
  assert.equal(await check(),false);
});

test("a blockhash expiring during signed simulation never reaches the send RPC",()=>{
  const {data,events,sends}=run("stale");
  assert.equal(data.ok,false);
  assert.equal(data.sent,false);
  assert.equal(sends,0);
  assert.equal(events.length,0);
});


for (const scene of ["group","group-drop"]) test("three closes share a receipt before three reopen slices: "+scene,()=>{
  const {data,sends,events}=run(scene,"reenter",3);
  assert.equal(data.ok,true);
  assert.equal(data.solBack,12);
  assert.ok(data.reopenSol>11.8 && data.reopenSol<12);
  assert.equal(data.landedSlices,3);
  assert.equal(sends,scene==="group"?4:5);
  assert.deepEqual(events.filter(e=>e.confirmed).map(e=>e.stage),["close_position","open","open","open"]);
  assert.equal(new Set(events.map(e=>e.hash)).size,4);
});

for (const scene of ["group-residual","group-reject","group-open","group-unknown"]) test("failed group cannot fall through to individual sends: "+scene,()=>{
  const {data,sends,events}=run(scene,"reenter",3);
  assert.equal(data.ok,false);
  const unsent=["group-open","group-reject"].includes(scene);
  assert.equal(sends,unsent?0:1);
  assert.equal(events.some(e=>e.stage==="open"),false);
  if (unsent) assert.equal(data.sent,false);
  else assert.equal(data.requiresAttention,true);
});

for (const script of ["claim_fee","close_position"]) test("standalone "+script+" checks the receipt",()=>{
  const {data,sends}=run("landed",script);
  assert.equal(data.ok,true);
  assert.equal(sends,1);
});
test("SOL-only close and swap stops after a grouped close",()=>{
  const {data,sends}=run("group-exit","reenter",3);
  assert.equal(data.ok,true);
  assert.equal(data.solBack,12);
  assert.equal(sends,1);
});
test("flip uses one confirmed group before opening on the bid side",()=>{
  const {data,sends,events}=run("group","flip_bidask",3);
  assert.equal(data.ok,true);
  assert.deepEqual(events.filter(e=>e.confirmed).map(e=>e.stage),["close_position","flip"]);
  assert.equal(sends,2);
});

test("non-SOL fees alone require a route before any reentry close",()=>{
  const {data,sends}=run("group-token-no-route","reenter",3);
  assert.equal(data.sent,false);
  assert.equal(sends,0);
  assert.match(data.error,/Rute swap/);
});
test("uncertain swap after close records the initial credit but never reopens",()=>{
  const {data,sends}=run("group-token-unknown","reenter",3);
  assert.equal(data.ok,false);
  assert.equal(data.stage,"swap");
  assert.equal(data.leftover.closeTokenRaw,"310");
  assert.equal(data.delivery.result,"no_ack");
  assert.equal(data.opened,undefined);
  assert.equal(sends,1);
});
test("reentry swaps the actual fee credit and funds three new slices from receipts",()=>{
  const {data,sends}=run("group-token-ok","reenter",3);
  assert.equal(data.ok,true);
  assert.equal(data.solBack,12.1);
  assert.equal(data.landedSlices,3);
  assert.equal(sends,4);
});
test("reentry skips tiny dust token fees (<0.015 SOL) and reopens all slices cleanly",()=>{
  const {data,sends}=run("group-token-dust","reenter",3);
  assert.equal(data.ok,true);
  assert.equal(data.swap?.skipped,true);
  assert.equal(data.swap?.reason,"dust");
  assert.equal(data.landedSlices,3);
  assert.equal(sends,4);
});
test("reentry without --bottom matches exact old position bin span instead of hardcoded 70%",()=>{
  const {data,sends}=run("group-match-old","reenter",3);
  assert.equal(data.ok,true);
  assert.equal(data.matchedBins,8);
  assert.equal(data.opened?.plan?.bins,8);
  assert.equal(data.landedSlices,3);
  assert.equal(sends,4);
});

// After the close and the sale, a moved price must not leave the SOL idle. The real reenter.mjs, local doubles only.
import assert from "node:assert/strict";
import test from "node:test";
import {mkdtempSync, mkdirSync, copyFileSync, writeFileSync, readFileSync, rmSync} from "node:fs";
import {tmpdir} from "node:os";
import {join} from "node:path";
import {spawnSync} from "node:child_process";

const OK={ok:true,results:[{slice:1,ok:true}]};
const MOVED={ok:false,sent:false,retryable:true,status:"price_moved",stage:"open",error:"Harga keluar dari batas. Refresh range. Belum dikirim."};

// bins: what getActiveBin answers, call by call (the last one repeats; "down" fails). answers: what open_ladder prints, run by run.
function run(bins,answers) {
  const root=mkdtempSync(join(tmpdir(),"lp-reopen-"));
  const dir=join(root,"executors","solana");
  const stub=(name,body)=>{
    mkdirSync(join(dir,"node_modules",name),{recursive:true});
    writeFileSync(join(dir,"node_modules",name,"index.js"),body);
  };
  try {
    mkdirSync(dir,{recursive:true});
    for (const name of ["reenter","recovery","safety","ladder","../trace"])
      copyFileSync(new URL("../"+name+".mjs",import.meta.url),join(dir,name+".mjs"));
    writeFileSync(join(dir,"keys.mjs"),'export const loadSigner=()=>({publicKey:"owner"});');
    writeFileSync(join(dir,"swap.mjs"),'export const sellToSol=async()=>{throw Error("nothing to sell")};');
    writeFileSync(join(dir,"rpc.mjs"),`export const rpcStats=()=>({}); export const trackedSend=send=>send();
      export const tradeConnection=()=>({getBalance:async()=>50000000000});`);
    writeFileSync(join(dir,"close_position.mjs"),`import {appendFileSync} from "node:fs";
      appendFileSync("closes","x"); console.log(JSON.stringify({ok:true,sent:true,lamports:"12000000000",received:{}}));`);
    writeFileSync(join(dir,"open_ladder.mjs"),`import {appendFileSync,readFileSync} from "node:fs";
      appendFileSync("opens",process.argv[process.argv.indexOf("--reference-bin")+1]+"\\n");
      const n=readFileSync("opens","utf8").trim().split("\\n").length;
      const all=${JSON.stringify(answers)}, r=all[Math.min(n,all.length)-1];
      console.log(JSON.stringify(r)); process.exit(r.ok?0:1);`);
    stub("@solana/web3.js","module.exports={PublicKey:class{},VersionedTransaction:{}};");
    stub("@meteora-ag/dlmm",`const bins=${JSON.stringify(bins)}; let n=0;
      const mint=id=>({toBase58:()=>id});
      module.exports={create:async()=>({
        lbPair:{binStep:20,tokenXMint:mint("token"),tokenYMint:mint("So11111111111111111111111111111111111111112")},
        refetchStates:async()=>{},
        getActiveBin:async()=>{const b=bins[Math.min(n++,bins.length-1)]; if(b==="down") throw Error("RPC timeout secret-url"); return {binId:b,price:"1"}},
        getPositionsByUserAndLbPair:async()=>({userPositions:[{publicKey:"p",positionData:{lowerBinId:-40,upperBinId:-1,
          totalXAmount:"0",totalYAmount:"12000000000",feeX:"0",feeY:"0"}}]})})};`);
    for (const f of ["closes","opens","events"]) writeFileSync(join(dir,f),"");
    const res=spawnSync(process.execPath,[join(dir,"reenter.mjs"),"--pool","pool","--positions","p","--reopen","--match-old"],
      {cwd:dir,encoding:"utf8",timeout:20000,env:{PATH:process.env.PATH,LP_OFFLINE:"1",LP_PRACTICE_MODE:"true",LP_EXEC_TRACE:join(dir,"events")}});
    const read=f=>readFileSync(join(dir,f),"utf8");
    return {data:JSON.parse(res.stdout.trim().split("\n").at(-1)),raw:res.stdout,closes:read("closes").length,
      opens:read("opens").trim().split("\n").filter(Boolean).map(Number)};
  } finally {rmSync(root,{recursive:true,force:true});}
}

test("a price that moved 7% while closing still opens, at the price of now",()=>{
  const r=run([0,0,-37],[OK]);
  assert.equal(r.data.ok,true);
  assert.deepEqual([r.closes,r.opens],[1,[-37]]);
});
test("a price that moved before the close still closes nothing",()=>{
  const r=run([0,-37],[OK]);
  assert.deepEqual([r.data.status,r.data.sent,r.closes,r.opens],["price_moved",false,0,[]]);
});
test("an open that signed nothing is planned again from a new price",()=>{
  const r=run([0,0,-10,-37],[MOVED,OK]);
  assert.equal(r.data.ok,true);
  assert.deepEqual([r.closes,r.opens],[1,[-10,-37]]);
});
test("three refusals end it, with the reason",()=>{
  const r=run([0,0,-10],[MOVED]);
  assert.deepEqual([r.data.ok,r.data.status,r.opens.length],[false,"partial",3]);
  assert.match(r.data.error,/Harga keluar dari batas/);
});
for (const [name,answer] of Object.entries({
  "was sent":{ok:false,sent:true,requiresAttention:true,status:"confirmation_unknown",error:"x"},
  "landed in part":{ok:false,sent:true,requiresAttention:true,status:"partial",results:[{slice:1,ok:true}],error:"x"},
  "expired after sending":{ok:false,sent:true,requiresAttention:true,status:"expired",error:"x"},
  "lacks money":{...MOVED,status:"insufficient_funds"},
})) test("never opened twice when it "+name,()=>{
  const r=run([0],[answer,OK]);
  assert.deepEqual([r.data.ok,r.data.requiresAttention,r.opens.length],[false,true,1]);
});
test("a failure after the close names its reason, not the RPC text",()=>{
  const r=run([0,0,"down"],[OK]);
  assert.match(r.data.error,/setelah reopen \(RPC belum siap\)/);
  assert.deepEqual([r.data.sent,r.data.requiresAttention,r.opens.length],[true,true,0]);
  assert.ok(!r.raw.includes("secret"));
});

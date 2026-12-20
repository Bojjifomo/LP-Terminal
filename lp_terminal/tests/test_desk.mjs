// Exercise the shipped pure renderers and status polling with no network or browser.
import test from "node:test";
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import vm from "node:vm";
const source=readFileSync(new URL("../web/app.js",import.meta.url),"utf8");
const section=(a,b)=>source.slice(source.indexOf(a),source.indexOf(b,source.indexOf(a)));
function setup(){
  const elements={};
  const ctx=vm.createContext({
    $:key=>elements[key]??={classList:{toggle(){},remove(){}}},
    chainId:()=>"solana", state:{}, fmtUsd:String, esc:String,
    getJson:async()=>ctx.response
  });
  vm.runInContext([
    section("const toNum =", "\n"),
    section("function safePfRow","async function loadPortfolio"),
    section("const desk=","function paintRPC"),
    "function paintRPC(){}",
    section("async function syncDesk","async function showAttention"),
    "this.ui=desk"
  ].join("\n"),ctx);
  return ctx;
}
const sample={state:"in",price:100,rangeMin:95,rangeMax:120,id:"p"};
test("single bin centred, near boundary and unavailable data",()=>{
  const c=setup();
  assert.equal(c.rangeData({...sample,rangeMin:100,rangeMax:100}).ratio,.5);
  c.ui.filter="near";
  assert.equal(c.matchesPosition(sample,{}),true);
  assert.equal(c.matchesPosition({...sample,price:105},{}),false);
  assert.equal(c.rangeData({}),null);
  assert.match(c.rangeStrip(sample),/5.00% ke OOR/);
});
test("fee coverage needs actual IL or a hold benchmark",()=>{
  const c=setup();
  assert.match(c.breakdown(c.safePfRow({feesUsd:4,pnlUsd:1})),/belum tersedia/);
  assert.match(c.breakdown(c.safePfRow({feesUsd:4,ilUsd:-2})),/menutup/);
  assert.match(c.breakdown(c.safePfRow({feesUsd:1,ilUsd:-2})),/Kurang/);
});
test("practice, live, malformed status and pause",async()=>{
  const c=setup();
  c.response={ok:true,items:[],practice:true,paused:false};
  await c.syncDesk();
  assert.equal(c.$("#practiceBar").textContent,"PRACTICE MODE");
  c.response.practice=false;c.response.paused=true;
  await c.syncDesk();
  assert.equal(c.$("#practiceBar").textContent,"LIVE REAL MONEY");
  assert.equal(c.$("#pauseAll").textContent,"Resume all");
  c.response={ok:true,items:[]};
  assert.equal(await c.syncDesk(),null);
  assert.equal(c.$("#practiceBar").textContent,"MODE UNKNOWN");
});
test("chain lock and attention filter distinguish other chains and rule-only holds",()=>{
  const c=setup();
  c.ui.filter="attention";
  c.ui.items=[{locked:true,chain:"bnb"}];
  assert.equal(c.locked(),"");
  c.ui.items=[{locked:true,chain:"solana"}];
  assert.match(c.locked(),/Locked/);
  c.ui.items=[{id:"p",chain:"solana",requiresAttention:true,ruleOnly:true}];
  assert.equal(c.locked(),"");
  assert.equal(c.matchesPosition(sample,{}),true);
  assert.equal(c.matchesPosition({...sample,id:"q"},{}),false);
});
test("Solana pending confirmation is distinguished from manual review",async()=>{
  const c=setup();
  c.response={ok:true,items:[{chain:"solana",requiresAttention:true,checking:true}],practice:false,paused:false};
  await c.syncDesk();
  assert.match(c.locked(),/dicek otomatis/);
  assert.doesNotMatch(c.$("#notice").textContent,/perlu rekonsiliasi/);
  const notices=[];
  c.toast=msg=>notices.push(msg);
  c.response.items=[];
  c.response.solanaRecovery={operationId:"op",status:"confirmed"};
  await c.syncDesk();
  await c.syncDesk();
  assert.equal(c.locked(),"");
  assert.equal(notices.length,1);
  assert.match(notices[0],/Jangan buka ulang/);
});
test("Zap progress follows only the matching operation through partial and resolution",async()=>{
  const c=setup();
  c.toast=()=>{};
  c.trade={ready:()=>true};
  const msg=c.$("#zMsg");
  msg.dataset={operation:"pending"};
  c.response={ok:true,items:[{operationId:"pending",chain:"solana",status:"partial",requiresAttention:true}],
    practice:false,paused:false,solanaRecovery:{operationId:"other",status:"confirmed"}};
  await c.syncDesk();
  assert.match(msg.textContent,/Sebagian/);
  assert.equal(c.$("#zOpen").disabled,true);
  c.response.items=[];
  c.response.solanaRecovery.operationId="pending";
  await c.syncDesk();
  assert.match(msg.textContent,/terkonfirmasi/);
  assert.equal(c.$("#zOpen").disabled,false);
});

test("native SOL preview and a stopped 1/3 ladder are never rendered as a running job",()=>{
  const c=setup();
  const p=c.solanaPreview({sol:12,realEnd:65,slices:[2,4,6].map(sol=>({sol,nearPct:0,farPct:65}))});
  assert.equal(p.total.toPrecision(6),"12.0000");
  assert.equal(p.slices.map(s=>s.amount.toPrecision(5)).join("/"),"2.0000/4.0000/6.0000");
  assert.equal(c.solanaPreview({sol:12,slices:[{}]}),null);
  const ladder={completed:1,total:3};
  assert.match(c.ladderStatus({ladder,locked:true}),/1\/3.*berjalan/);
  assert.match(c.ladderStatus({ladder,status:"confirmation_unknown"}),/1\/3.*berhenti.*Jangan kirim ulang/);
});

test("expired opens identify the delivery outcome and retain the public signature",async()=>{
  const c=setup();
  c.toast=()=>{};
  c.trade={ready:()=>true};
  const msg=c.$("#zMsg");
  msg.dataset={operation:"expired-open"};
  const item={operationId:"expired-open",action:"open",status:"expired",
    hashes:["a".repeat(88)],delivery:{result:"rate_limited",forwards:1}};
  c.response={ok:true,items:[],practice:false,paused:false,solanaRecovery:item};
  await c.syncDesk();
  assert.match(msg.textContent,/429.*Attention/);
  assert.equal(c.$("#zOpen").disabled,false);
  assert.match(c.expiryHistory(item),/a{88}/);
  assert.doesNotMatch(c.expiryHistory(item),/data-review|button/);
  assert.equal(c.expiryHistory({...item,hashes:["bad id"]}),"");
});

test("a closed ladder and a missing swap never imply a reopened position",()=>{
  const c=setup();
  const row={chain:"solana",action:"reenter",stage:"swap",completedStages:["close_position"],checking:true};
  assert.match(c.swapProgress(row),/Jangan kirim ulang/);
  assert.match(c.swapProgress({...row,swapOutcome:"expired"}),/kedaluwarsa/);
  assert.match(c.swapProgress({...row,swapOutcome:"confirmed"}),/Belum ada bukti buka ulang/);
  assert.match(c.swapProgress({...row,action:"closeswap"}),/tidak membuka posisi/);
  assert.equal(c.swapProgress({...row,stage:"open"}),"");
});

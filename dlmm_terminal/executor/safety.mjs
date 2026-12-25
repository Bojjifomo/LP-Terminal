import { setTimeout as sleep } from "node:timers/promises";
import { createRequire } from "node:module";
import { trackedSend } from "./rpc.mjs";
import { simulateSigned, readReceipt, packCloses, sliceFate } from "./recovery.mjs";
import { trace, beforeFirstSignature } from "../../lp_terminal/executors/trace.mjs";

export function chunks(active, width, isX, limit=69) {
  if (![active,width,limit].every(Number.isSafeInteger) || width<1 || limit<1 || width>100000)
    throw Error("Invalid bin range");
  const ranges=[];
  let edge=active;
  while (width) {
    const n=Math.min(width,limit);
    ranges.push(isX ? {minBinId:edge+1,maxBinId:edge+n} : {minBinId:edge-n,maxBinId:edge-1});
    edge+=isX?n:-n;
    width-=n;
  }
  return ranges;
}

export function checkPrice(from, to, binStep, tolerance) {
  const change = Math.abs(Math.expm1((to-from)*Math.log1p(binStep/10000)))*100;
  if (!(binStep>0 && tolerance>0 && tolerance<=5 && change<=tolerance)) throw Error("Active price moved");
}

// Keep the stricter of the venue minimum and the operator's remaining budget.
// The venue quote already includes fees and price impact.
export function quoteFloor(fair,loss) {
  if (!(Number.isFinite(fair) && fair>0 && loss>0 && loss<=50))
    throw Error("Invalid price or loss limit");
  return BigInt(Math.ceil(fair*(1-loss/100)));
}

export function remainingBps(out,floor) {
  const amount=BigInt(out);
  if (amount<floor || floor<=0n) throw Error("Quote below loss limit");
  return Math.min(300,Number((amount-floor)*10000n/amount));
}

function quoteFresh(started) {
  const age=Date.now()-started;
  return Number.isSafeInteger(started) && age>=0 && age<=15000;
}

export function checkQuote(minimum,fair,loss,started) {
  if (!(Number.isFinite(fair) && fair>0 && loss>0 && loss<=50 && quoteFresh(started))
      || BigInt(minimum)<=0n || BigInt(minimum)<quoteFloor(fair,loss))
    throw Error("Stale quote or minimum below loss limit");
}

export function childResult(text,code) {
  try {
    const r=JSON.parse(text.trim().split("\n").at(-1));
    if (r?.ok===false || (code===0 && r?.ok===true && !r.requiresAttention)) return r;
  } catch {}
  return {ok:false,sent:true,requiresAttention:true,status:"confirmation_unknown",error:"Invalid child result"};
}

// Encode the public signature, never the transaction or signer material.
function signature(bytes) {
  if (bytes?.length!==64 || !bytes.some(Boolean)) throw Error("Unsigned transaction");
  let n=BigInt("0x"+Buffer.from(bytes).toString("hex")), s="";
  while(n) {
    s="123456789ABCDEFGHJKLMNPQRSTUVWXYZabcdefghijkmnopqrstuvwxyz"[Number(n%58n)]+s;
    n/=58n;
  }
  return "1".repeat(bytes.findIndex(Boolean))+s;
}

function recordFailure(sig,stage,outcome,err) {
  const code=err.InstructionError?.[1]?.Custom;
  try { trace(sig,stage,false,{outcome,programCode:Number.isSafeInteger(code)?code:undefined}); }
  catch { throw Object.assign(Error("Trace failure"),{sent:true,signature:sig}); }
}

// Keep the original SDK subscription alive alongside recent HTTP reads.
// Both observers refer to the same signed bytes, including after a lost send reply.
// A confirmed status ends observation, a failed observer cannot win the race.
async function observeSigned(connection,sig,expiry,accepted,probe,relay) {
  const control=new AbortController();
  const signal=control.signal;
  const hasSdk=typeof connection.onSignature==="function";
  const deadline=setTimeout(()=>control.abort(),45000);
  const cancelled=new Promise((_,reject)=>{
    signal.addEventListener("abort",()=>reject(Error("Observation ended")),{once:true});
  });
  function sdk() {
    // Same confirmed subscription used by web3.js sendAndConfirmTransaction.
    // We own HTTP polling and cancellation, so a failed history query cannot
    // cancel the subscription or leave an unhandled SDK polling rejection.
    return new Promise((resolve,reject)=>{
      let ended=false;
      const id=connection.onSignature(sig,result=>{
        ended=true;
        if (result?.err===null || result?.err) resolve({...result,via:"sdk"});
        else reject(Error("Missing SDK status"));
      },"confirmed");
      signal.addEventListener("abort",()=>{
        if (!ended) Promise.resolve().then(()=>connection.removeSignatureListener(id)).catch(()=>{});
        reject(Error("Observation ended"));
      },{once:true});
    });
  }
  async function verifyPosition() {
    for (const delay of [1500,3500,8000,12000]) {
      await sleep(delay,undefined,{signal});
      try { if (await probe()) return {err:null,via:"position"}; } catch {}
    }
    throw Error("Position not verified");
  }
  async function poll() {
    let i=0, missing=0, relays=0, observed=false;
    while (!signal.aborted) {
      await sleep([accepted?350:0,500,1000,1500][i]??2000,undefined,{signal});
      try {
        // History lookup can be disabled or rate-limited even on a healthy trading node.
        const opts=i%5===4 ? {searchTransactionHistory:true} : undefined;
        const status=(await connection.getSignatureStatuses([sig],opts))?.value?.[0];
        missing=status===null ? missing+1 : 0;
        if (status!=null) observed=true; // includes a processed or failed packet
        if (["confirmed","finalized"].includes(status?.confirmationStatus) &&
            (status.err===null || status.err)) return {...status,via:"status"};
      } catch { missing=0; }
      if (signal.aborted) break;
      if (connection.getTransaction && ((!accepted && i===0) || i%4===2)) {
        try {
          const tx=await connection.getTransaction(sig,{commitment:"confirmed",maxSupportedTransactionVersion:0});
          if (tx!=null) observed=true;
          if (tx?.transaction?.signatures?.[0]===sig && tx.meta?.err===null)
            return {err:null,via:"receipt"};
        } catch {}
      }
      if (++i%3===0 && !signal.aborted) {
        try {
          const limit=expiry.lastValidBlockHeight;
          const finalized=await connection.getBlockHeight("finalized");
          if (finalized>limit) break;
          // Only missing statuses can trigger forwarding. Never issue a new
          // signature, change RPC, skip preflight or retry an observed packet.
          if (relay && !observed && missing>=3 && relays<2 && !signal.aborted &&
              Number.isSafeInteger(finalized) && finalized>=0 && finalized<limit) {
            const height=await connection.getBlockHeight("confirmed");
            if (!Number.isSafeInteger(height) || height<finalized || height>=limit || signal.aborted) continue;
            relays++;
            missing=0;
            if (await relay()===false) observed=true;
          }
        } catch {}
      }
    }
    throw Error("Status unavailable");
  }
  try {
    const observers=[poll()];
    if (hasSdk) observers.push(sdk());
    if (probe) observers.push(verifyPosition());
    return await Promise.race([Promise.any(observers),cancelled]);
  } catch { return null; }
  finally { clearTimeout(deadline); control.abort(); }
}

export async function submit(connection, tx, expiry, stage, finalOpen=false, slice=null, closed=[]) {
  const raw=tx.serialize();
  const sig=signature(tx.signature || tx.signatures[0]);
  const currentHeight=await connection.getBlockHeight("confirmed");
  if (!Number.isSafeInteger(expiry.lastValidBlockHeight) || !Number.isSafeInteger(currentHeight) ||
      currentHeight<0 || currentHeight>=expiry.lastValidBlockHeight) throw Error("Expired before send");
  const positionAction=["open","close_position","claim_fee","flip"].includes(stage);
  if (positionAction && connection.simulateTransaction) {
    const {VersionedTransaction}=createRequire(import.meta.url)("@solana/web3.js");
    await simulateSigned(connection,raw,bytes=>VersionedTransaction.deserialize(bytes),closed);
    const height=await connection.getBlockHeight("confirmed");
    if (!Number.isSafeInteger(height) || height>=expiry.lastValidBlockHeight)
      throw Error("Blockhash expired before broadcast");
    beforeFirstSignature();
  }
  const quotedSwap=stage==="swap" && expiry.quoteStarted!=null;
  if (quotedSwap && !quoteFresh(expiry.quoteStarted)) throw Error("Stale quote before submission");
  const progress=slice ? {slice:slice.number,slices:slice.count,endOfSlice:slice.last} : {};
  trace(sig,stage,false,{lastValidBlockHeight:expiry.lastValidBlockHeight,finalOpen,...progress});
  // Leave forwarding to the RPC for the lifetime of the blockhash for both position actions
  // and swaps; capping swaps at maxRetries: 3 drops them after ~1s on congested slots.
  const options={skipPreflight:false,preflightCommitment:"confirmed"};
  const forward=()=>trackedSend(()=>connection.sendRawTransaction(raw,options));
  const delivery={result:"no_ack",forwards:0};
  try {
    delivery.result=(await forward())===sig ? "accepted" : "mismatch";
  } catch (error) {
    if (error?.rejection) {
      recordFailure(sig,stage,"rejected",error.rejection);
      // Stop the outer loop even on a definitive rejection. Python checks
      // earlier legs before deciding whether the wallet can be released.
      throw Object.assign(Error("RPC preflight rejected"),{sent:true,signature:sig,status:"rejected"});
    }
    if (/429|too many requests/i.test(String(error?.message))) delivery.result="rate_limited";
  }
  async function relay() {
    // Only forward the original bytes while both quote and blockhash are live.
    // No fresh quote, different route or new signature after an uncertain send.
    if (quotedSwap && !quoteFresh(expiry.quoteStarted)) return false;
    delivery.forwards++;
    try {
      const id=await forward();
      if (id!==sig) return false;
      delivery.result="accepted";
    } catch (error) {
      // A later refusal cannot disprove the original delivery.
      if (error?.rejection) return false;
    }
  }
  // Once transport has started, even an unexpected observer failure is sent.
  // Otherwise the outer slice builder could treat it as a pre-send failure.
  const retry=(positionAction || quotedSwap) && delivery.result!=="mismatch" ? relay : null;
  const status=await observeSigned(connection,sig,expiry,delivery.result==="accepted",slice?.probe,retry).catch(()=>null);
  if (status?.err && status.confirmationStatus==="finalized") {
    recordFailure(sig,stage,"reverted",status.err);
  }
  if (status?.err!==null) throw Object.assign(Error(status?.err?"Transaction reverted":"Confirmation unknown"),
    {sent:true,signature:sig,delivery,lastValidBlockHeight:expiry.lastValidBlockHeight,requiresAttention:true,status:status?.err?"reverted":"confirmation_unknown"});
  try { trace(sig,stage,true,{...progress,via:status.via}); } catch { throw Object.assign(Error("Trace failure"),{sent:true,signature:sig}); }
  return sig;
}

// Settle a slice that ended as confirmation_unknown. Only "dropped" allows the caller to
// sign that slice again. Every other answer keeps the original uncertain result.
export async function settleSlice(connection,error,position,slice,options) {
  if (error?.status!=="confirmation_unknown" || !error.signature || error.delivery?.result==="mismatch" ||
      typeof slice?.probe!=="function") return "unknown";
  const sig=error.signature;
  const fate=await sliceFate(connection,{sig,position,funded:slice.probe,
    lastValidBlockHeight:error.lastValidBlockHeight},options).catch(()=>({state:"unknown"}));
  if (fate.state==="landed") {
    try { trace(sig,"open",true,{slice:slice.number,slices:slice.count,endOfSlice:slice.last,via:"late"}); }
    catch { return "unknown"; }
  }
  if (fate.state==="dropped") {
    // Python's interlock needs this evidence. Without it the slice must not be signed again.
    try { trace(sig,"open",false,{outcome:"expired"}); } catch { return "unknown"; }
  }
  if (fate.state==="reverted") {
    try { recordFailure(sig,"open","reverted",fate.err); } catch { return "unknown"; }
    error.status="reverted";
  }
  return fate.state;
}

export async function sendOnce(connection,tx,signers,stage,finalOpen=false,slice=null,closed=[],quoteStarted=null) {
  const expiry=await connection.getLatestBlockhash("confirmed");
  tx.recentBlockhash=expiry.blockhash;
  tx.lastValidBlockHeight=expiry.lastValidBlockHeight;
  const keys=typeof signers==="function"?signers(tx):signers;
  tx.feePayer=keys[0].publicKey;
  if (stage==="swap" && quoteStarted!=null && !quoteFresh(quoteStarted)) throw Error("Stale quote before signing");
  beforeFirstSignature();
  tx.sign(...keys);
  return submit(connection,tx,{...expiry,quoteStarted},stage,finalOpen,slice,closed);
}

export async function proceeds(connection,sig,owner,closed=[]) {
  const data=await readReceipt(connection,sig);
  const meta=data?.meta;
  const message=data.transaction.message;
  const keys=(message?.staticAccountKeys ?? message?.accountKeys ?? []).map(k=>String(k.pubkey??k));
  const unavailable=()=>Object.assign(Error("Receipt unavailable"),{sent:true,signature:sig});
  if (meta?.err!==null || keys[0]!==String(owner) ||
      ![meta.preBalances?.[0],meta.postBalances?.[0]].every(Number.isSafeInteger)) throw unavailable();
  // ClosePositionIfEmpty may succeed without closing. Never roll over an
  // account still holding rent or liquidity as if it had disappeared.
  for (const id of closed) {
    const i=keys.indexOf(String(id));
    if (i<=0 || !(meta.preBalances[i]>0) || meta.postBalances[i]!==0) throw unavailable();
  }
  const tokens={};
  for (const [balances,sign] of [[meta.preTokenBalances,-1n],[meta.postTokenBalances,1n]]) {
    for (const b of balances || []) if(b.owner===String(owner))
      tokens[b.mint]=(tokens[b.mint]||0n)+sign*BigInt(b.uiTokenAmount.amount);
  }
  // An SDK unwrap may also release WSOL that predated this transaction.
  // Exclude that inventory from the capital used by reentry and flip.
  const wrapped=tokens.So11111111111111111111111111111111111111112 || 0n;
  const net=BigInt(meta.postBalances[0])-BigInt(meta.preBalances[0]);
  return {tokens,lamports:net+(wrapped<0n?wrapped:0n)};
}

// Null means unsupported BEFORE signing. Any failure after that point must
// stop the caller, never fall back to closing those positions individually.
export async function closeTogether(connection,dlmm,signer,positions,checkFresh) {
  if (positions.length<2 || positions.length>3 ||
      positions.some(p=>p.positionData.upperBinId-p.positionData.lowerBinId>=70)) return null;
  const require=createRequire(import.meta.url);
  const web3=require("@solana/web3.js"), BN=require("bn.js");
  const owner=signer.publicKey;
  const ids=positions.map(p=>String(p.publicKey));
  if (new Set(ids).size!==ids.length || positions.some(p=>String(p.positionData.owner)!==String(owner)))
    throw Error("Invalid position selection");
  // At most three independent SDK builds. Complete all of them before
  // signing so a failed build cannot strand earlier closes.
  const built=await Promise.all(positions.map(async ({publicKey,positionData:d})=>{
    return dlmm.removeLiquidity({user:owner,position:publicKey,
      fromBinId:d.lowerBinId,toBinId:d.upperBinId,bps:new BN(10000),shouldClaimAndClose:true});
  }));
  if (built.some(parts=>parts.length!==1)) return null;
  const tx=packCloses(web3,built.flat(),owner,dlmm.program.programId);
  if (!tx) return null;
  const prio = (() => {
    const n = Number(process.env.SOLANA_PRIORITY_FEE);
    return Number.isFinite(n) && n >= 10_000 && n <= 2_000_000 ? Math.round(n) : 150_000;
  })();
  if (web3.ComputeBudgetProgram?.setComputeUnitPrice && Array.isArray(tx.instructions)) {
    tx.instructions.unshift(web3.ComputeBudgetProgram.setComputeUnitPrice({ microLamports: prio }));
  }
  await checkFresh();
  const sig=await sendOnce(connection,tx,[signer],"close_position",false,null,ids);
  try {
    const delta=await proceeds(connection,sig,owner,ids);
    // One receipt covers the group. Never count its proceeds per position.
    return {ok:true,positions:ids,signatures:[sig],received:delta.tokens,lamports:String(delta.lamports)};
  } catch {
    throw Object.assign(Error("Unverified close group"),{sent:true,signature:sig,status:"partial"});
  }
}

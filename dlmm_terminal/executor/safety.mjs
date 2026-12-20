import { setTimeout as sleep } from "node:timers/promises";
import { createRequire } from "node:module";
import { trackedSend } from "./rpc.mjs";
import { simulateSigned, readReceipt } from "./recovery.mjs";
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

export function checkQuote(minimum,fair,loss,started) {
  if (!(Number.isFinite(fair) && fair>0 && loss>0 && loss<=50 && Date.now()-started<=15000)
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

export async function submit(connection, tx, expiry, stage, finalOpen=false, slice=null) {
  const raw=tx.serialize();
  const sig=signature(tx.signature || tx.signatures[0]);
  if (!Number.isSafeInteger(expiry.lastValidBlockHeight) ||
      await connection.getBlockHeight("confirmed")>expiry.lastValidBlockHeight) throw Error("Expired before send");
  if (["open","close_position"].includes(stage) && connection.simulateTransaction) {
    const {VersionedTransaction}=createRequire(import.meta.url)("@solana/web3.js");
    await simulateSigned(connection,raw,bytes=>VersionedTransaction.deserialize(bytes));
    if (stage==="open") {
      const height=await connection.getBlockHeight("confirmed");
      if (!Number.isSafeInteger(height) || height>=expiry.lastValidBlockHeight)
        throw Error("Blockhash expired before broadcast");
    }
    beforeFirstSignature();
  }
  const progress=slice ? {slice:slice.number,slices:slice.count,endOfSlice:slice.last} : {};
  trace(sig,stage,false,{lastValidBlockHeight:expiry.lastValidBlockHeight,finalOpen,...progress});
  // As with the original SDK path, leave forwarding to the RPC for the
  // lifetime of the blockhash. Only open uses this delivery policy.
  const options={skipPreflight:false,preflightCommitment:"confirmed",
    ...(stage==="open" ? {} : {maxRetries:3})};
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
  const retry=stage==="open" && delivery.result!=="mismatch" ? relay : null;
  const status=await observeSigned(connection,sig,expiry,delivery.result==="accepted",slice?.probe,retry).catch(()=>null);
  if (status?.err && status.confirmationStatus==="finalized") {
    recordFailure(sig,stage,"reverted",status.err);
  }
  if (status?.err!==null) throw Object.assign(Error(status?.err?"Transaction reverted":"Confirmation unknown"),
    {sent:true,signature:sig,delivery,requiresAttention:true,status:status?.err?"reverted":"confirmation_unknown"});
  try { trace(sig,stage,true,{...progress,via:status.via}); } catch { throw Object.assign(Error("Trace failure"),{sent:true,signature:sig}); }
  return sig;
}

export async function sendOnce(connection,tx,signers,stage,finalOpen=false,slice=null) {
  const expiry=await connection.getLatestBlockhash("confirmed");
  tx.recentBlockhash=expiry.blockhash;
  tx.lastValidBlockHeight=expiry.lastValidBlockHeight;
  const keys=typeof signers==="function"?signers(tx):signers;
  tx.feePayer=keys[0].publicKey;
  beforeFirstSignature();
  tx.sign(...keys);
  return submit(connection,tx,expiry,stage,finalOpen,slice);
}

export async function proceeds(connection,sig,owner) {
  const data=await readReceipt(connection,sig);
  const meta=data?.meta;
  const account=data?.transaction.message.staticAccountKeys?.[0] ?? data?.transaction.message.accountKeys?.[0];
  if (!meta || meta.err || String(account)!==String(owner)) throw Object.assign(Error("Receipt unavailable"),{sent:true,signature:sig});
  const tokens={};
  for (const [balances,sign] of [[meta.preTokenBalances,-1n],[meta.postTokenBalances,1n]]) {
    for (const b of balances || []) if(b.owner===String(owner))
      tokens[b.mint]=(tokens[b.mint]||0n)+sign*BigInt(b.uiTokenAmount.amount);
  }
  return {tokens,lamports:BigInt(meta.postBalances[0])-BigInt(meta.preBalances[0])};
}

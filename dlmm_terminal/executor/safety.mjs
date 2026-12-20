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

export async function submit(connection, tx, expiry, stage, finalOpen=false) {
  const raw=tx.serialize();
  const sig=signature(tx.signature || tx.signatures[0]);
  if (!Number.isSafeInteger(expiry.lastValidBlockHeight) ||
      await connection.getBlockHeight("confirmed")>expiry.lastValidBlockHeight) throw Error("Expired before send");
  if (["open","close_position"].includes(stage) && connection.simulateTransaction) {
    const {VersionedTransaction}=createRequire(import.meta.url)("@solana/web3.js");
    await simulateSigned(connection,raw,bytes=>VersionedTransaction.deserialize(bytes));
    beforeFirstSignature();
  }
  trace(sig,stage,false,{lastValidBlockHeight:expiry.lastValidBlockHeight,finalOpen});
  let status, accepted=false;
  try {
    const id=await trackedSend(()=>connection.sendRawTransaction(raw,{
      skipPreflight:false,preflightCommitment:"confirmed",maxRetries:3
    }));
    accepted=id===sig;
  } catch (error) {
    if (error.rejection) {
      recordFailure(sig,stage,"rejected",error.rejection);
      // Stop the outer loop even on a definitive rejection. Python checks
      // earlier legs before deciding whether the wallet can be released.
      throw Object.assign(Error("RPC preflight rejected"),{sent:true,signature:sig,status:"rejected"});
    }
  }
  // HTTP-only providers may have no websocket service. Confirm the exact
  // signed message over the same HTTP transport; never sign a replacement.
  const delays=accepted ? [300,500,800,1200,1800,...Array(12).fill(2000)] : [0,500,1500];
  for (const [index,delay] of delays.entries()) {
    if (delay) await new Promise(resolve=>setTimeout(resolve,delay));
    try {
      const item=(await connection.getSignatureStatuses([sig],{searchTransactionHistory:true}))?.value?.[0];
      if (["confirmed","finalized"].includes(item?.confirmationStatus) && "err" in item) {
        status=item;
        break;
      }
    } catch {}
    if (!connection.getTransaction || (accepted && index%4!==3 && index!==delays.length-1)) continue;
    try {
      const receipt=await connection.getTransaction(sig,{commitment:"confirmed",maxSupportedTransactionVersion:0});
      if (receipt?.transaction?.signatures?.[0]===sig && receipt.meta?.err===null) {
        status=receipt.meta;
        break;
      }
    } catch {}
  }
  if (status?.err && status.confirmationStatus==="finalized") {
    recordFailure(sig,stage,"reverted",status.err);
  }
  if (status?.err!==null) throw Object.assign(Error(status?.err?"Transaction reverted":"Confirmation unknown"),
    {sent:true,signature:sig,requiresAttention:true,status:status?.err?"reverted":"confirmation_unknown"});
  try { trace(sig,stage,true); } catch { throw Object.assign(Error("Trace failure"),{sent:true,signature:sig}); }
  return sig;
}

export async function sendOnce(connection,tx,signers,stage,finalOpen=false) {
  const expiry=await connection.getLatestBlockhash("confirmed");
  tx.recentBlockhash=expiry.blockhash;
  tx.lastValidBlockHeight=expiry.lastValidBlockHeight;
  const keys=typeof signers==="function"?signers(tx):signers;
  tx.feePayer=keys[0].publicKey;
  beforeFirstSignature();
  tx.sign(...keys);
  return submit(connection,tx,expiry,stage,finalOpen);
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

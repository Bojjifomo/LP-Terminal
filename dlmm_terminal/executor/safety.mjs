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

export function checkQuote(minimum,fair,loss,started) {
  if (!(Number.isFinite(fair) && fair>0 && loss>0 && loss<=50 && Date.now()-started<=15000)
      || BigInt(minimum)<=0n || BigInt(minimum)<BigInt(Math.ceil(fair*(1-loss/100))))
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

export async function submit(connection, tx, expiry, stage) {
  const raw=tx.serialize();
  const sig=signature(tx.signature || tx.signatures[0]);
  if (!Number.isSafeInteger(expiry.lastValidBlockHeight) ||
      await connection.getBlockHeight("confirmed")>expiry.lastValidBlockHeight) throw Error("Expired before send");
  trace(sig,stage);
  let status;
  try {
    const id=await connection.sendRawTransaction(raw,{skipPreflight:false,maxRetries:3});
    if(id!==sig) throw Error("Signature mismatch");
    status=(await connection.confirmTransaction({...expiry,signature:sig},"confirmed")).value;
  } catch {
    const seen=await connection.getSignatureStatuses([sig],{searchTransactionHistory:true}).catch(()=>null);
    const item=seen?.value?.[0];
    if (["confirmed","finalized"].includes(item?.confirmationStatus)) status=item;
  }
  if (status?.err!==null) throw Object.assign(Error(status?.err?"Transaction reverted":"Confirmation unknown"),
    {sent:true,signature:sig,requiresAttention:true,status:status?.err?"reverted":"confirmation_unknown"});
  try { trace(sig,stage,true); } catch { throw Object.assign(Error("Trace failure"),{sent:true,signature:sig}); }
  return sig;
}

export async function sendOnce(connection,tx,signers,stage) {
  const expiry=await connection.getLatestBlockhash("confirmed");
  tx.recentBlockhash=expiry.blockhash;
  tx.lastValidBlockHeight=expiry.lastValidBlockHeight;
  const keys=typeof signers==="function"?signers(tx):signers;
  tx.feePayer=keys[0].publicKey;
  beforeFirstSignature();
  tx.sign(...keys);
  return submit(connection,tx,expiry,stage);
}

export async function proceeds(connection,sig,owner) {
  const data=await connection.getTransaction(sig,{commitment:"confirmed",maxSupportedTransactionVersion:0});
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

import { statSync } from "node:fs";
import { trace, beforeFirstSignature, previousTx } from "../trace.mjs";

export function limit(pct, cap=5) {
  if (!Number.isFinite(pct) || pct<0.01 || pct>cap) throw Error("Invalid execution limit");
  return BigInt(Math.floor(pct*100));
}
export function floorAmount(amount,pct=1) {
  if (amount<0n) throw Error("Invalid amount");
  return amount-amount*limit(pct,50)/10000n;
}

export function minimum(amount,forward,sqrt,fee,loss) {
  const square=BigInt(sqrt)**2n, q=1n<<192n;
  const ppm=BigInt(Math.round(fee*1e6));
  if (amount<=0n || square<=0n || ppm<0n || ppm>=1000000n) throw Error("Invalid quote");
  const n=amount*(forward?square:q)*(1000000n-ppm)*(10000n-(loss===0?0n:limit(loss,50)));
  const d=(forward?q:square)*10000000000n;
  if (n<d) return 0n;
  return (n+d-1n)/d;
}

export function withdrawal(pos,sqrt) {
  const lo=Number(pos.tickLower), hi=Number(pos.tickUpper);
  if (!(lo>=-887272 && hi<=887272 && hi>lo)) throw Error("Invalid range");
  const q=1n<<96n;
  const a=BigInt(Math.floor(1.0001**(lo/2)*2**96)), b=BigInt(Math.floor(1.0001**(hi/2)*2**96));
  const p=sqrt<a?a:sqrt>b?b:BigInt(sqrt);
  const L=BigInt(pos.liquidity);
  const amount0Min=floorAmount(L*(b-p)*q/(p*b)), amount1Min=floorAmount(L*(p-a)/q);
  if (L && !(amount0Min || amount1Min)) throw Error("Dust withdrawal");
  return {amount0Min,amount1Min};
}

export function checkTick(before,after,pct=1) {
  if (![before,after].every(Number.isInteger) || Math.abs(1.0001**(after-before)-1)*10000>Number(limit(pct)))
    throw Error("Price moved beyond budget");
}

export function checkQuote(start,router,built,amount,minimumOut) {
  if (Date.now()-start>15000 || !router || router.toLowerCase()!==built?.toLowerCase() ||
      !(minimumOut>0n && amount>=minimumOut)) throw Error("Stale or inconsistent route");
}

export function attributable(before,after,received) {
  if (received<0n || after-before<received) throw Error("Unverified proceeds");
  return received;
}

// An earlier open may still land. With its nonce the chain runs one of the two, never both.
async function replacePrevious(wallet,request) {
  const old=previousTx();
  if (!old || old.from.toLowerCase()!==String(wallet.address).toLowerCase()) return wallet.populateTransaction(request);
  if (await wallet.provider.getTransactionCount(wallet.address,"latest")>old.nonce)
    throw Object.assign(Error("Previous transaction settled"),{previous:true});
  const prepared=await wallet.populateTransaction({...request,nonce:old.nonce});
  for (const hash of old.hashes || []) {
    const tx=await wallet.provider.getTransaction(hash).catch(()=>null);
    if (!tx) continue;
    // A node takes a replacement only when it pays at least 10% more.
    const more=v=>BigInt(v ?? 0)*9n/8n+1n, most=(a,b)=>BigInt(a ?? 0)>b ? BigInt(a) : b;
    const cap=more(tx.maxFeePerGas ?? tx.gasPrice);
    if (prepared.maxFeePerGas!=null) {
      prepared.maxPriorityFeePerGas=most(prepared.maxPriorityFeePerGas,more(tx.maxPriorityFeePerGas ?? tx.gasPrice));
      prepared.maxFeePerGas=most(most(prepared.maxFeePerGas,cap),prepared.maxPriorityFeePerGas);
    } else prepared.gasPrice=most(prepared.gasPrice,cap);
  }
  return prepared;
}

const APPROVE=/^0x(095ea7b3|87517c45)/i;           // ERC-20 and Permit2

// Sign once. Log the deterministic transaction hash before transport can become ambiguous.
export async function broadcast(wallet,request,hashOf,stage) {
  const prepared=await replacePrevious(wallet,request);
  beforeFirstSignature();
  const raw=await wallet.signTransaction(prepared);
  const hash=hashOf(raw);
  // The nonce and the sender show later whether a lost transaction can still land.
  trace(hash,stage,false,{nonce:prepared.nonce,from:wallet.address,...(APPROVE.test(prepared.data) ? {approve:true} : {})});
  try {
    const tx=await wallet.provider.broadcastTransaction(raw);
    if (tx.hash!==hash) throw Error("Hash mismatch");
    return tx;
  } catch {
    // A relay can accept the signed bytes and lose its reply. Recover the
    // original response by hash only. Never populate a second nonce here.
    try {
      const found=await wallet.provider.getTransaction(hash);
      if (found?.hash===hash && typeof found.wait==="function") return found;
    } catch {}
    throw Object.assign(Error("Submission unknown"),{sent:true,hash,requiresAttention:true});
  }
}
export async function receipt(tx,stage="transaction") {
  let r;
  try { r=await tx.wait(1,180000); } catch (e) { r=e.receipt; }
  if (!r) {
    try { r=await tx.provider.getTransactionReceipt(tx.hash); } catch {}
  }
  if (r?.hash===tx.hash && r?.status===0) trace(tx.hash,stage,false,{outcome:"reverted"});
  if (!r || r.hash!==tx.hash || r.status!==1)
    throw Object.assign(Error(r?.status===0?"Reverted":"Confirmation unknown"),{sent:true,hash:tx.hash,requiresAttention:true});
  trace(tx.hash,stage,true);
  return r;
}

// Only the unified runner owns a fresh trace. A standalone CLI or an unreadable
// trace cannot prove absence of an earlier approval, withdrawal or swap.
export function executionFailure(err, extra={}) {
  const info={...extra,ok:false};
  let empty=false;
  try { empty=statSync(process.env.LP_EXEC_TRACE).size===0; } catch {}
  if (!empty || err?.sent || err?.hash || info.sent || info.requiresAttention ||
      info.leftover || info.steps?.some(s=>s.hash)) {
    return {...info,error:"Periksa hasil transaksi.",sent:true,requiresAttention:true,
      ...(err?.hash ? {hash:err.hash} : {})};
  }
  const text=String(err?.shortMessage || err?.message || "");
  let error="Gagal menyiapkan transaksi. Cek pool dan parameter.";
  if (/insufficient|saldo|funds/i.test(text)) error="Saldo deposit atau gas tidak cukup.";
  else if (/429|too many requests/i.test(text)) error="RPC 429. Tunggu sebelum mencoba lagi.";
  else if (/timeout|socket|fetch|network/i.test(text)) error="RPC tidak merespons.";
  else if (/slippage|price moved|route|quote/i.test(text)) error="Harga atau rute di luar batas. Refresh quote.";
  else if (/revert|estimateGas/i.test(text)) error="Simulasi ditolak. Cek range dan allowance.";
  if (err?.previous) error="Transaksi buka posisi yang tadi baru saja selesai di chain. Cek Portfolio dulu.";
  return {...info,error:error+" Belum dikirim.",stage:info.step || "prepare",
    sent:false,retryable:true,requiresAttention:false};
}

// Divide the approved quote once in integer units. Rounding each slice on
// its own can make the final mint exceed allowance by one unit.
export function ladderUnits(total,count) {
  if (!Number.isInteger(count) || count<1 || count>12) throw Error("Invalid slice count");
  const weight=BigInt(count*(count+1)/2);
  if (total<weight) throw Error("Dust ladder");
  let used=0n;
  return Array.from({length:count},(_,i)=>{
    const units=i===count-1 ? total-used : total*BigInt(i+1)/weight;
    used+=units;
    return units;
  });
}

// A cached ERC-20 balance may include only the first of several receipts.
// Wait for the complete delta without consuming unrelated inventory.
export async function waitForDelta(read,before,expected,wait=ms=>new Promise(r=>setTimeout(r,ms))) {
  if (expected<=0n) throw Error("Missing proceeds");
  for (const delay of [0,350,700,1400,2800,3600]) {
    if (delay) await wait(delay);
    const after=await read();
    if (after-before>=expected) return attributable(before,after,expected);
  }
  throw Error("Unverified proceeds");
}

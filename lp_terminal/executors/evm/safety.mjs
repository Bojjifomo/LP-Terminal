import { trace, beforeFirstSignature } from "../trace.mjs";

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

// Sign once. Log the deterministic transaction hash before transport can become ambiguous.
export async function broadcast(wallet,request,hashOf,stage) {
  const prepared=await wallet.populateTransaction(request);
  beforeFirstSignature();
  const raw=await wallet.signTransaction(prepared);
  const hash=hashOf(raw);
  trace(hash,stage);
  try {
    const tx=await wallet.provider.broadcastTransaction(raw);
    if (tx.hash!==hash) throw Error("Hash mismatch");
    return tx;
  } catch {
    throw Object.assign(Error("Submission unknown"),{sent:true,hash,requiresAttention:true});
  }
}
export async function receipt(tx,stage="transaction") {
  let r;
  try { r=await tx.wait(1,180000); } catch (e) { r=e.receipt; }
  if (!r || r.hash!==tx.hash || r.status!==1)
    throw Object.assign(Error(r?.status===0?"Reverted":"Confirmation unknown"),{sent:true,hash:tx.hash,requiresAttention:true});
  trace(tx.hash,stage,true);
  return r;
}

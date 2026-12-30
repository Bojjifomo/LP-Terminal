// Record only public identifiers. The Python interlock owns the per-operation file.
import { appendFileSync, existsSync, statSync, writeFileSync } from "node:fs";
export function trace(hash, stage, confirmed=false, evidence={}) {
  if (!process.env.LP_EXEC_TRACE) return;
  if (!/^(0x[\da-f]{64}|[1-9A-HJ-NP-Za-km-z]{80,90})$/i.test(hash)) throw Error("Invalid transaction ID");
  appendFileSync(process.env.LP_EXEC_TRACE, JSON.stringify({...evidence, hash, stage, confirmed})+"\n",
    {mode:0o600, flush:true});
}

// The lost open that the first transaction of this run has to replace, see core/pending_open.py.
export function previousTx() {
  const file=process.env.LP_EXEC_TRACE, raw=process.env.LP_PREVIOUS_TX;
  if (!file || !raw || statSync(file).size>0) return null;
  const p=JSON.parse(raw);
  if (!Number.isSafeInteger(p.nonce) || p.nonce<0 || typeof p.from!=="string") throw Error("Invalid previous transaction");
  return p;
}

// The gate covers the first signature. Later legs use their own price guards;
// an already submitted transaction must never be reported as retryable.
export function beforeFirstSignature() {
  const file=process.env.LP_EXEC_TRACE;
  const deadline=process.env.LP_SIGN_DEADLINE_MS;
  if (!file || !deadline || statSync(file).size>0) return;
  const tripped=existsSync(file+".tripped");
  if (tripped || !(Date.now()<=Number(deadline))) {
    writeFileSync(file+".expired",tripped?"circuit":"expired",{mode:0o600});
    throw Error("Preflight expired");
  }
}

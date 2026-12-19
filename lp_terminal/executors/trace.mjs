// Record only public identifiers. The Python interlock owns the per-operation file.
import { appendFileSync } from "node:fs";
export function trace(hash, stage, confirmed=false) {
  if (!process.env.LP_EXEC_TRACE) return;
  if (!/^(0x[\da-f]{64}|[1-9A-HJ-NP-Za-km-z]{80,90})$/i.test(hash)) throw Error("Invalid transaction ID");
  appendFileSync(process.env.LP_EXEC_TRACE, JSON.stringify({hash, stage, confirmed})+"\n",
    {mode:0o600, flush:true});
}

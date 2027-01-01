// Small rules around selling and reading, for the BNB, Elysium and Robinhood executors. Solana, Ink and X Layer do not use this file.
import { readFileSync } from "node:fs";

export const MAX_SLIPPAGE = 5;                     // safety.mjs refuses more than this, and it only looks after the LP is gone

/** The slippage a sale really uses: a wider setting is brought back to the limit instead of stopping a sale halfway. */
export const saleSlippage = pct => Math.min(MAX_SLIPPAGE, pct);

/** Slippage for one quote, so that the worst fill still pays at least `floor`. Never wider than asked. */
export function slippageAbove(quoted, floor, pct) {
  if (quoted <= floor || quoted <= 0n) throw Error("Quote below the loss limit");
  const room = Number((quoted - floor) * 10000n / quoted) / 100;
  return Math.min(saleSlippage(pct), room);
}

/** Transactions signed in this run, approvals left out. null when there is no trace to read: then nothing is proven. */
export function signedSales(file = process.env.LP_EXEC_TRACE) {
  if (!file) return null;
  try {
    const lines = readFileSync(file, "utf8").split("\n").filter(Boolean).map(l => JSON.parse(l));
    const approvals = new Set(lines.filter(e => e.approve).map(e => e.hash));      // the confirmation line no longer says it
    return new Set(lines.map(e => e.hash).filter(h => !approvals.has(h))).size;
  } catch { return null; }
}

/** True only when the trace proves that nothing but an approval was signed since `before`, and the error does not say otherwise. */
export const provenUnsent = (err, before, now = signedSales()) => !err?.sent && !err?.hash && before !== null && now !== null && now === before;

/** A read that failed because of the node, not because the contract answered no. */
export function nodeTrouble(e) {
  if (e?.code === "BAD_DATA") return false;
  if (e?.code === "CALL_EXCEPTION") return !e.data && !/revert/i.test(String(e.info?.error?.message || ""));
  return true;
}

/** Runs a read, and once more after a short pause when the node was the problem. */
export async function readTwice(fn, wait = 400) {
  try { return await fn(); } catch (e) {
    if (!nodeTrouble(e)) throw e;
    await new Promise(r => setTimeout(r, wait));
    return fn();
  }
}

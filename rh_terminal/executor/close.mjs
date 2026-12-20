// Close (burn: withdraw 100% + collect fees) or claim fees from positions, one transaction.
//   node close.mjs --ids 123,124 [--claim] [--dry-run --owner 0x..]
import { withdrawal } from "../../lp_terminal/executors/evm/safety.mjs";
import { pathToFileURL } from "node:url";
import { quoteSide, slot0, args, done, fail, pickTradeProvider, loadSigner, positionInfo, closeCalldata, sendTx, deadline,
  receivedFromLogs, ethDeltaAt, POSITION_MANAGER, ZERO } from "./lib.mjs";

export async function closePositions({ ids, claim = false, dry = false, owner, signer = null, expectedPool, reentry = false }) {
  if (!dry && !signer) signer = loadSigner((await pickTradeProvider()));
  if (!dry && !signer) throw new Error("no RH_PRIVATE_KEY in .env");
  const who = (dry ? owner : signer.address).toLowerCase();
  const pr = signer ? signer.provider : (await pickTradeProvider());
  if (!ids.length || new Set(ids.map(String)).size!==ids.length) throw Error("Invalid position list");
  const ps = [];
  for (const id of ids) {
    const p = await positionInfo(pr, id);
    if (expectedPool && p.poolId.toLowerCase()!==expectedPool.toLowerCase()) throw Error("Position pool mismatch");
    if (reentry && quoteSide(p.key)===null) throw Error("Unsupported quote");
    if (p.owner !== who) throw new Error(`position ${id} belongs to ${p.owner}, not ${who}`);
    if (ps.length && p.poolId!==ps[0].poolId) throw Error("Mixed pools");
    ps.push(p);
  }
  // All NFTs have been checked against one pool. Use a single fresh slot
  // for withdrawal bounds and the later re-entry price comparison.
  if (!claim && !dry) {
    const spot=await slot0(pr,ps[0].poolId);
    for (const p of ps) {
      p.referenceTick=spot.tick;
      if (p.liquidity>0n) Object.assign(p,withdrawal(p,spot.sqrtPriceX96));
    }
  }
  const cur = [...new Set(ps.flatMap(p => [p.key.currency0, p.key.currency1]))];
  const data = closeCalldata(ps, who, deadline(), claim);
  const r = await sendTx(signer, { to: POSITION_MANAGER, data, label: `${claim ? "claim" : "close"} ${ps.length}` }, { dryRun: dry, from: who });
  let received = {};
  if (!dry) {
    received = receivedFromLogs(r.logs, who, cur);
    // native ETH: balance change across the block, gas added back, so it is what the positions paid out
    if (cur.includes(ZERO)) received[ZERO] = (await ethDeltaAt(pr, who, r.block)) + (r.fee || 0n);
  }
  return { tx: r, positions: ps, received, owner: who, provider: pr };
}

if (import.meta.url === pathToFileURL(process.argv[1]).href) {
  const a = args();
  try {
    const ids = String(a.ids || "").split(",").filter(Boolean).map(x => BigInt(x));
    if (!ids.length) throw new Error("--ids required");
    const r = await closePositions({ ids, claim: !!a.claim, dry: !!a["dry-run"], owner: a.owner });
    done({ ok: true, dryRun: !!a["dry-run"], hash: r.tx.hash, ids: ids.map(String), received: r.received });
  } catch (e) { fail(e); }
}

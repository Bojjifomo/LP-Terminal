// Open a SOL-only ladder on a Meteora DLMM pool, RH style: `slices` positions of equal
// width in bins, from the price (or `top`% below it) down to `bottom`% below it, holding
// 1:2:...:n of the SOL (slice 1, next to the price, the smallest; the deepest the
// biggest). Each slice is a Spot position (flat inside). Same plan as MET Pool's
// MET.planLadder, so the phone and the terminal open the same ladder.
//
//   node open_ladder.mjs --pool P --sol 8 --slices 5 --bottom 70 [--top 0] [--strategy spot]
//        --plan                 print the plan only (no RPC writes, no key)
//        --dry-run --owner PK   build + simulate every slice, send nothing
//        --build --owner PK     build, sign with the new position keys only, print base64
//                               transactions for a wallet (Phantom) to sign and send
//        (default)              sign with the trading key and send, one slice after another
//
// env: SOLANA_RPC_URL (required except --plan), DLMM_PRIVATE_KEY or DLMM_KEYPAIR (default mode only).
// Output is one JSON object on stdout.
import { unsent, rentFor, fundedPosition } from "./recovery.mjs";
import { sendOnce, checkPrice, settleSlice } from "./safety.mjs";
import fs from "node:fs";
import { createRequire } from "node:module";

const require = createRequire(import.meta.url);
const DLMMmod = require("@meteora-ag/dlmm");
const { Keypair, PublicKey, ComputeBudgetProgram } = require("@solana/web3.js");
const BN = require("bn.js");
const DLMM = DLMMmod.default ?? DLMMmod;
const { StrategyType } = DLMMmod;

const WSOL = "So11111111111111111111111111111111111111112";
const arg = (n, d) => { const i = process.argv.indexOf(`--${n}`); return i > 0 ? process.argv[i + 1] : d; };
const flag = n => process.argv.includes(`--${n}`);
const out = o => { fs.writeSync(1,JSON.stringify({ ...o, rpc: rpcStats() }, (k, v) => (typeof v === "bigint" ? v.toString() : v)) + "\n"); };
const fail = (msg, extra) => { out({ ...unsent(msg,"open"), ...extra }); process.exit(1); };

import { planLadder } from "./ladder.mjs";
import { loadSigner } from "./keys.mjs";
import { tradeConnection, withReadConnection, rpcStats } from "./rpc.mjs";

// Unhandled SDK errors during setup have no transaction. Once submission starts
// only the per-transaction handler may assert that nothing was sent.
let started=false;
process.once("uncaughtException", e=>{
  out(started ? {ok:false,requiresAttention:true,status:"confirmation_unknown",stage:"open"} : unsent(e,"open"));
  process.exit(1);
});
const pool = arg("pool"), sol = Number(arg("sol")), slices = Number(arg("slices", "5"));
const bottom = Number(arg("bottom", "70")), top = Number(arg("top", "0"));
const strategyName = String(arg("strategy", "spot")).toLowerCase();
const strategyType = { spot: StrategyType.Spot, curve: StrategyType.Curve, bidask: StrategyType.BidAsk }[strategyName];
const slippagePct = Number(arg("slippage", "3"));
const mode = flag("plan") ? "plan" : flag("build") ? "build" : flag("dry-run") ? "dry-run" : "send";
// --retry-slices '[{"lo":-929,"hi":-728,"lamports":"500000000"}, ...]': open exactly these slices (the ones an earlier run did not
// manage), at their old bin ranges, if the price is still above them. Without it the plan comes from the current price.
let retrySlices = null;
if (arg("retry-slices")) {
  try { retrySlices = JSON.parse(arg("retry-slices")).map(x => ({ lo: Number(x.lo), hi: Number(x.hi), width: Number(x.hi) - Number(x.lo) + 1, lamports: BigInt(x.lamports) })); }
  catch (e) { fail("--retry-slices is not valid JSON: " + e.message); }
}
if (!pool || !(sol > 0 || arg("retry-slices")) || !(slices >= 1 && slices <= 20) || !(bottom > top && bottom < 100) || strategyType == null) {
  fail("usage: --pool P --sol N --slices 1-20 --bottom 1-99 [--top 0] [--strategy spot|curve|bidask] [--plan|--dry-run|--build] [--owner PK]");
}
// --plan is read-only and runs on every size change in the web modal: keep it off the keyed RPC
// (Helius free tier) unless the public node fails. Everything that sends uses the keyed RPC.

let signer = null, owner = null;
if (mode === "send") {
  try { signer = loadSigner(); } catch (e) { fail("trading key: " + e.message); }
  if (!signer) fail("no trading key: set DLMM_PRIVATE_KEY (or DLMM_KEYPAIR) in .env");
  owner = signer.publicKey;
} else if (arg("owner")) {
  owner = new PublicKey(arg("owner"));
} else if (mode !== "plan") {
  fail("--owner PUBKEY is needed for --dry-run / --build");
}

let connection, dlmm;
if (mode === "plan") {
  dlmm = await withReadConnection(c => { connection = c; return DLMM.create(c, new PublicKey(pool)); });
} else {
  connection = tradeConnection();
  dlmm = await DLMM.create(connection, new PublicKey(pool));
}
const lb = dlmm.lbPair;
const solIsX = lb.tokenXMint.toBase58() === WSOL;
if (!solIsX && lb.tokenYMint.toBase58() !== WSOL) fail("not a SOL pool");
const active = await dlmm.getActiveBin();
const lamports = retrySlices ? retrySlices.reduce((a, x) => a + x.lamports, 0n) : BigInt(Math.round(sol * 1e9));
const plan = retrySlices
  ? { slices: retrySlices.map((x, i) => ({ ...x, nearPct: 0, farPct: 0 })), bins: retrySlices.reduce((a, x) => a + x.width, 0), raised: 0, wide: retrySlices.filter(x => x.width > 70).length, realTop: 0, realEnd: 0 }
  : planLadder({ activeId: active.binId, binStep: lb.binStep, solIsX, lamports, slices, top, range: bottom, exact: !flag("split") });
if (!plan.slices.length || plan.slices.some(s=>s.lamports<=0n || !Number.isSafeInteger(s.lo) || !Number.isSafeInteger(s.hi) || s.hi<s.lo))
  fail("Invalid or empty slice");
const reference = Number(arg("reference-bin", active.binId));
checkPrice(reference, active.binId, lb.binStep, slippagePct);
const summary = {
  pool, binStep: lb.binStep, solIsX, activeId: active.binId, strategy: strategyName, sol, bottom, top,
  bins: plan.bins, raised: plan.raised, wide: plan.wide, realTop: plan.realTop, realEnd: plan.realEnd,
  slices: plan.slices.map(s => ({ lo: s.lo, hi: s.hi, width: s.width, sol: Number(s.lamports) / 1e9, nearPct: s.nearPct, farPct: s.farPct })),
};
if (mode === "plan") {
  // The unified Zap preview uses total/amount. Keep the native SOL fields too.
  out({ok:true,mode,plan:{...summary,total:sol,quoteSymbol:"SOL",
    slices:summary.slices.map(row=>({...row,amount:row.sol}))}});
  process.exit(0);
}

const balance = await connection.getBalance(owner);
const need = Number(lamports + rentFor(plan.slices) + 20000000n);
if (balance < need && mode !== "build") {
  // build mode lets the wallet itself refuse; the others stop here
  fail(`wallet holds ${(balance / 1e9).toFixed(3)} SOL, this needs about ${(need / 1e9).toFixed(3)} with rent and a 0.02 reserve`, { plan: summary });
}

// ---- build one slice's transactions from the pool's CURRENT state -------------------------------------------
async function buildSlice(s, posKp) {
  const params = {
    positionPubKey: posKp.publicKey, user: owner,
    totalXAmount: new BN(solIsX ? s.lamports.toString() : "0"),
    totalYAmount: new BN(solIsX ? "0" : s.lamports.toString()),
    strategy: { minBinId: s.lo, maxBinId: s.hi, strategyType, ...(solIsX ? { singleSidedX: true } : {}) },
    slippage: slippagePct,
  };
  let txs;
  if (s.width <= 70) txs = [await dlmm.initializePositionAndAddLiquidityByStrategy(params)];
  else {
    // wider than a standard position: create it extended, then fill it chunk by chunk
    const create = await dlmm.createExtendedEmptyPosition(s.lo, s.hi, posKp.publicKey, owner);
    txs = [create, ...(await dlmm.addLiquidityByStrategyChunkable(params))];
  }
  // Priority fee so slices land in 1-2 slots instead of queuing.
  const prio = (() => {
    const n = Number(process.env.SOLANA_PRIORITY_FEE);
    return Number.isFinite(n) && n >= 10_000 && n <= 2_000_000 ? Math.round(n) : 150_000;
  })();
  if (!txs.length) throw Error("No transactions");
  for (const tx of txs) {
    if (!tx.instructions.some(ix=>ix.programId.equals(ComputeBudgetProgram.programId) && ix.data[0]===3))
      tx.instructions.unshift(ComputeBudgetProgram.setComputeUnitPrice({ microLamports: prio }));
  }
  return txs;
}
// The new position account signs only the transaction that creates it; the later chunks of an extended slice don't list it.
const needsPos = (tx, kp) => tx.compileMessage().accountKeys.slice(0, tx.compileMessage().header.numRequiredSignatures).some(k => k.equals(kp.publicKey));
const sleep = ms => new Promise(r => setTimeout(r, ms));
// An uncertain submission must never be rebuilt, including by the outer slice loop. The one
// exception is a slice that settleSlice proves expired and absent from the finalized chain.
const sliceOk = (s, activeId) => (solIsX ? s.lo >= activeId : s.hi <= activeId);
const errText = e => unsent(e,"open").error;

if (mode === "dry-run" || mode === "build") {
  const results = [];
  for (const [i, s] of plan.slices.entries()) {
    const posKp = Keypair.generate();
    const txs = await buildSlice(s, posKp);
    const r = { slice: i + 1, position: posKp.publicKey.toBase58(), lo: s.lo, hi: s.hi, sol: Number(s.lamports) / 1e9,
      txs: txs.length, ...(s.width > 70 ? { extended: s.width } : {}) };
    const raw = [];
    for (const [j, tx] of txs.entries()) {
      const { blockhash, lastValidBlockHeight } = await connection.getLatestBlockhash("confirmed");
      tx.feePayer = owner; tx.recentBlockhash = blockhash; tx.lastValidBlockHeight = lastValidBlockHeight;
      // later transactions of an extended slice need the position to exist: only the first can be simulated
      if (j === 0) {
        const sim = await connection.simulateTransaction(tx);
        r.simulate = sim.value.err ? { err: sim.value.err, logs: (sim.value.logs || []).slice(-6) } : "ok";
      }
      if (mode === "build") {
        if (needsPos(tx, posKp)) tx.partialSign(posKp);
        raw.push(tx.serialize({ requireAllSignatures: false, verifySignatures: false }).toString("base64"));
      }
    }
    if (mode === "build") { r.tx = raw[0]; r.txs = raw; }
    results.push(r);
  }
  const okAll = results.every(r => r.simulate === "ok");
  out({ ok: okAll, mode, plan: summary, results });
  process.exit(okAll ? 0 : 1);
}

// ---- send: slice by slice, each built right before it is sent --------------------------------------------------
// Build with fresh state. Stop at the first unsuccessful slice to avoid holes.
const results = [], failedSlices = [];
const MAX_RESENDS = 2;                       // per ladder: more drops than this means the network is not usable now
let resends = 0;
let lastFailure;
for (const [i, s] of plan.slices.entries()) {
  const r = { slice: i + 1, lo: s.lo, hi: s.hi, sol: Number(s.lamports) / 1e9, ...(s.width > 70 ? { extended: s.width } : {}) };
  results.push(r);
  let done = false, lastErr = null;
  for (let attempt = 1; attempt <= 3 && !done; attempt++) {
    const posKp = Keypair.generate();
    let created = false, sigs = [], txs = [], sending = null;
    try {
      await dlmm.refetchStates();
      const act = await dlmm.getActiveBin();
      if (!sliceOk(s, act.binId)) throw Object.assign(new Error(`price moved: the active bin is now ${act.binId}, this slice (${s.lo}..${s.hi}) is no longer on SOL's side`), { final: true });
      txs = await buildSlice(s, posKp);
      r.position = posKp.publicKey.toBase58(); r.txs = txs.length;
      for (let j = 0; j < txs.length; j++) {
        // getActiveBin reads the pair again. A second full state reload is
        // only needed after a preceding transaction in an extended slice.
        if (j>0) await dlmm.refetchStates();
        const current = await dlmm.getActiveBin();
        // The price limit decides whether the ladder may start. Once a part is in, the bins are fixed and stopping
        // leaves half a ladder: the rest goes in as planned, unless the price has reached this slice.
        if (!created && !results.some(x=>x.ok)) checkPrice(reference,current.binId,lb.binStep,slippagePct);
        if (!sliceOk(s,current.binId)) throw Error("Bin crossed");
        txs[j].feePayer = owner;
        started=true;
        const endOfSlice=j===txs.length-1;
        const last=i===plan.slices.length-1 && endOfSlice;
        const progress={number:i+1,count:plan.slices.length,last:endOfSlice};
        sending=progress;
        const keys=t=>{
          if (!needsPos(t,posKp)) return [signer];
          if (txs.length===1 && s.width<=70)
            progress.probe=()=>fundedPosition(connection,dlmm,posKp.publicKey,owner,s);
          return [signer,posKp];
        };
        sigs.push(await sendOnce(connection,txs[j],keys,"open",last,progress));
        created = true;
      }
      r.signature = sigs[sigs.length - 1]; r.signatures = sigs; r.ok = true; r.attempts = attempt;
      if (r.dropped) delete r.error;
      done = true;
    } catch (e) {
      lastErr = e;
      if (e.sent && !created && txs.length===1) {
        const fate=await settleSlice(connection,e,posKp.publicKey,sending);
        if (fate==="landed") {
          delete r.error;
          Object.assign(r,{signature:e.signature,signatures:[e.signature],ok:true,attempts:attempt});
          done=true;
          break;
        }
        if (fate==="dropped") {
          (r.dropped ||= []).push(e.signature);
          delete r.position;
          r.error="Slice tidak masuk chain dan sudah kedaluwarsa";
          if (attempt===3 || resends>=MAX_RESENDS) break;
          resends++;
          continue;                          // rebuilt from fresh state, behind the same price guards
        }
      }
      r.error = e.sent || created ? "Periksa hasil transaksi" : errText(e);
      if (created || e.sent) {
        Object.assign(r,{ok:false,partial:true,signatures:sigs,signature:e.signature});
        out({ok:false,sent:true,requiresAttention:true,status:e.status || "partial",stage:"open",delivery:e.delivery,results,error:"Status transaksi sedang diperiksa. Jangan buka ulang."});
        process.exit(1);
      }
      if (e.final || attempt===3) break;
      await sleep(2500 * attempt);
    }
  }
  if (!done) {
    r.ok = false;
    r.error = (r.error || errText(lastErr)) + (r.partial ? ` (only part of it is in: position ${r.position})` : r.orphan ? ` (empty position ${r.orphan} left: close it)` : "");
    if (!r.partial) failedSlices.push({ slice: i + 1, lo: s.lo, hi: s.hi, lamports: s.lamports.toString(), width: s.width, error: r.error });
    lastFailure = lastErr;
    break;
  }
}
// slices never tried (stopped early) count as failed too, so they can be opened again
for (let i = results.length; i < plan.slices.length; i++) {
  const s = plan.slices[i];
  failedSlices.push({ slice: i + 1, lo: s.lo, hi: s.hi, lamports: s.lamports.toString(), width: s.width, error: "not tried (an earlier slice kept failing)" });
}
const okAll = results.length === plan.slices.length && results.every(r => r.ok);
const failure=results.some(r=>r.ok)
  ? {status:"partial",requiresAttention:true,sent:true,stage:"open",error:"Sebagian ladder sudah masuk. Cek posisi."}
  : results.some(r=>r.dropped)
  ? {status:"expired",requiresAttention:true,sent:true,stage:"open",error:"Slice tidak masuk chain. SOL masih di wallet."}
  : unsent(lastFailure,"open");
out({ ok: okAll, mode, plan: summary, results, ...(okAll ? {} : { ...failure,failedSlices }) });
process.exit(okAll ? 0 : 1);

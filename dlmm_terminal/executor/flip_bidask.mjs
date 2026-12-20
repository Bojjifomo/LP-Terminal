// Native Meteora DLMM Bid-Ask Flip on Solana (same bin range width as previous position, NO swap).
//   node flip_bidask.mjs --pool P --positions p1,p2 [--to ask|bid] [--dry-run --owner PK]
// - --to ask: close old position(s), keep ALL returned converted tokens (no swap), open single-sided
//   token-only Meteora StrategyType.BidAsk directly ABOVE activeBinId with the exact same bin span as before.
// - --to bid: close old position(s), open single-sided SOL-only Meteora StrategyType.BidAsk directly
//   BELOW activeBinId with the exact same bin span as before.
import { rawFloor, unsent } from "./recovery.mjs";
import { sendOnce, chunks as rangeChunks, checkPrice, childResult, closeTogether } from "./safety.mjs";
import { spawnSync } from "node:child_process";
import { createRequire } from "node:module";
import { fileURLToPath } from "node:url";
import { dirname, join } from "node:path";
import { loadSigner } from "./keys.mjs";
import { tradeConnection, rpcStats } from "./rpc.mjs";

const require = createRequire(import.meta.url);
const { Keypair, PublicKey, ComputeBudgetProgram } = require("@solana/web3.js");
const DLMMmod = require("@meteora-ag/dlmm");
const BN = require("bn.js");

const DLMM = DLMMmod.default ?? DLMMmod;
const { StrategyType } = DLMMmod;
const SOL_MINT = "So11111111111111111111111111111111111111112";
const HERE = dirname(fileURLToPath(import.meta.url));
const MAX_BINS_PER_POS = 69;

const argv = process.argv.slice(2);
const arg = (k, d = null) => { const i = argv.indexOf("--" + k); return i >= 0 ? argv[i + 1] : d; };
const flag = k => argv.includes("--" + k);
const step = (stage, msg, extra = {}) => {
  process.stderr.write("@@P " + JSON.stringify({ stage, msg, ...extra }) + "\n");
};
const out = o => {
  process.stdout.write(JSON.stringify({ ...o, rpc: rpcStats() }, (k, v) => (typeof v === "bigint" ? v.toString() : v)) + "\n");
};
let closing=false;
const fail = (msg, extra = {}) => {
  out(closing ? {ok:false,sent:true,requiresAttention:true,status:"partial",error:"Periksa hasil flip.",...extra}
              : unsent(msg,"flip"));
  process.exit(1);
};
process.once("uncaughtException",error=>fail(error));
const sleep = ms => new Promise(r => setTimeout(r, ms));

function child(script, args) {
  const r = spawnSync("node", [join(HERE, script), ...args], { encoding: "utf8", env: process.env, timeout: 240_000 });
  return childResult(r.stdout || "", r.status);
}

function needsPos(tx, posKp) {
  const k = posKp.publicKey.toBase58();
  return tx.instructions.some(ix => ix.keys.some(m => m.isSigner && m.pubkey.toBase58() === k));
}

const pool = arg("pool");
const positions = (arg("positions") || "").split(",").map(s => s.trim()).filter(Boolean);
const to = String(arg("to", "ask")).toLowerCase();
const slippagePct = Number(arg("slippage", "3"));
const dry = flag("dry-run");
if (!pool || !positions.length || !["ask", "bid"].includes(to)) {
  fail("usage: --pool P --positions p1,p2 [--to ask|bid] [--dry-run --owner PK]");
}

const signer = dry ? null : loadSigner();
const owner = dry ? (arg("owner") ? new PublicKey(arg("owner")) : fail("--owner needed for --dry-run")) : signer.publicKey;
const connection = tradeConnection();

step("read", `Membaca pool & bin span ${positions.length} posisi lama…`);
const lb = await DLMM.create(connection, new PublicKey(pool));
const active = await lb.getActiveBin();
const xMint = lb.tokenX.publicKey.toBase58(), yMint = lb.tokenY.publicKey.toBase58();
const solIsX = xMint === SOL_MINT;
const tokenMint = solIsX ? yMint : xMint;

// Measure exact bin span of previous position(s)
const { userPositions } = await lb.getPositionsByUserAndLbPair(owner);
const byKey = new Map(userPositions.map(p => [p.publicKey.toBase58(), p]));
let minBin = Infinity, maxBin = -Infinity, expectedTok = 0n, expectedSol = 0n;
for (const pk of positions) {
  const p = byKey.get(pk);
  if (!p) fail("Position missing");
  const lo = Number(p.positionData.lowerBinId);
  const hi = Number(p.positionData.upperBinId);
  if (lo < minBin) minBin = lo;
  if (hi > maxBin) maxBin = hi;
  const xAmt = rawFloor(p.positionData.totalXAmount || "0");
  const yAmt = rawFloor(p.positionData.totalYAmount || "0");
  expectedTok += solIsX ? yAmt : xAmt;
  expectedSol += solIsX ? xAmt : yAmt;
}
if (![xMint,yMint].includes(SOL_MINT) || new Set(positions).size!==positions.length) fail("Invalid positions");
const span = maxBin-minBin+1;
const tokenIsX = !solIsX;
// In Meteora DLMM: bins ABOVE activeBinId hold Token X; bins BELOW activeBinId hold Token Y.
const depositIsX = to === "ask" ? tokenIsX : solIsX;

const buildChunks = (id,width) => rangeChunks(id,width,depositIsX,MAX_BINS_PER_POS);

const previewChunks = buildChunks(active.binId, span);
if (dry) {
  out({
    ok: true, dryRun: true, mode: `flip-${to}`, pool, activeId: active.binId, span, strategy: "BidAsk",
    chunks: previewChunks,
    expectedTokenRaw: expectedTok.toString(), expectedSolLamports: expectedSol.toString(),
  });
  process.exit(0);
}

checkPrice(active.binId,active.binId,lb.lbPair.binStep,slippagePct);
if ((to==="ask"?expectedTok:expectedSol) < BigInt(previewChunks.length)) fail("Insufficient proceeds for chunks");
const closed = [];
let group;
try {
  group=await closeTogether(connection,lb,signer,positions.map(id=>byKey.get(id)),async()=>{
    checkPrice(active.binId,(await lb.getActiveBin()).binId,lb.lbPair.binStep,slippagePct);
  });
} catch(e) {
  closing=!!e.sent;
  fail(e,{stage:"close",status:e.status || "confirmation_unknown",signatures:[e.signature].filter(Boolean)});
}
if (group) { closing=true; closed.push(group); }
else for (let i = 0; i < positions.length; i++) {
  const p = positions[i];
  step("close", `Menutup posisi ${i + 1}/${positions.length} (${p.slice(0, 6)}…)…`);
  closing=true;
  const r = child("close_position.mjs", ["--pool", pool, "--position", p]);
  closed.push({position:p,...r});
  if (i===0 && !r?.ok && r?.sent===false && r.retryable===true && !r.requiresAttention) {
    out(r);
    process.exit(1);
  }
  if (!r?.ok) fail(`close ${p} failed: ${r?.error || "?"}`, { step: "close", closed });
}

const returned = closed.reduce((a,r)=>a+BigInt(to==="ask"?r.received?.[tokenMint] || 0:r.lamports),0n);
const useRaw = returned-(to==="ask"?0n:50000000n);
if (useRaw<BigInt(previewChunks.length)) fail("Insufficient confirmed proceeds",{closed,sent:true,status:"partial"});

// Re-open with native Meteora StrategyType.BidAsk using exact same bin span
await lb.refetchStates();
const freshActive = await lb.getActiveBin();
checkPrice(active.binId,freshActive.binId,lb.lbPair.binStep,slippagePct);
const chunks = buildChunks(freshActive.binId, span);
const opened = [];
const perChunk = useRaw / BigInt(chunks.length);

for (let i = 0; i < chunks.length; i++) {
  const { minBinId: lo, maxBinId: hi } = chunks[i];
  const amt = i === chunks.length - 1 ? useRaw - perChunk * BigInt(chunks.length - 1) : perChunk;
  step("open", `Membuka BidAsk ${to.toUpperCase()} slice ${i + 1}/${chunks.length} (bin ${lo}..${hi}, span ${span})…`);
  const posKp = Keypair.generate();
  const built = await lb.initializePositionAndAddLiquidityByStrategy({
    positionPubKey: posKp.publicKey,
    user: owner,
    totalXAmount: new BN(depositIsX ? amt.toString() : "0"),
    totalYAmount: new BN(depositIsX ? "0" : amt.toString()),
    strategy: {
      minBinId: lo,
      maxBinId: hi,
      strategyType: StrategyType.BidAsk,
      ...(depositIsX ? { singleSidedX: true } : {}),
    },
    slippage: slippagePct,
  });
  const txs = Array.isArray(built) ? built : [built];
  let lastSig = null;
  for (const tx of txs) {
    tx.instructions.unshift(ComputeBudgetProgram.setComputeUnitPrice({ microLamports: 50_000 }));
    await lb.refetchStates();
    const now = (await lb.getActiveBin()).binId;
    checkPrice(active.binId,now,lb.lbPair.binStep,slippagePct);
    if (depositIsX ? lo<=now : hi>=now) fail("Bin crossed",{sent:true,status:"partial",closed,opened});
    lastSig = await sendOnce(connection,tx,t=>needsPos(t,posKp)?[signer,posKp]:[signer],"flip");
  }
  step("opened", `BidAsk slice ${i + 1}/${chunks.length} terbuka!`, { hash: lastSig, ok: true });
  opened.push({ position: posKp.publicKey.toBase58(), minBinId: lo, maxBinId: hi, signature: lastSig });
}

out({ ok: true, mode: `flip-${to}`, strategy: "BidAsk", span, closed, positions: opened.map(x => x.position), opened });

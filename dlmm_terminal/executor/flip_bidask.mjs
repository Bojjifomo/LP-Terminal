// Native Meteora DLMM Bid-Ask Flip on Solana (same bin range width as previous position, NO swap).
//   node flip_bidask.mjs --pool P --positions p1,p2 [--to ask|bid] [--dry-run --owner PK]
// - --to ask: close old position(s), keep ALL returned converted tokens (no swap), open single-sided
//   token-only Meteora StrategyType.BidAsk directly ABOVE activeBinId with the exact same bin span as before.
// - --to bid: close old position(s), open single-sided SOL-only Meteora StrategyType.BidAsk directly
//   BELOW activeBinId with the exact same bin span as before.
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
const fail = (msg, extra = {}) => { out({ ok: false, error: msg, ...extra }); process.exit(1); };
const sleep = ms => new Promise(r => setTimeout(r, ms));

function child(script, args) {
  const r = spawnSync("node", [join(HERE, script), ...args], { encoding: "utf8", env: process.env, timeout: 240_000 });
  const line = (r.stdout || "").trim().split("\n").reverse().find(l => l.startsWith("{"));
  return line ? JSON.parse(line) : { ok: false, error: (r.stderr || r.stdout || `exit ${r.status}`).slice(-400) };
}

function needsPos(tx, posKp) {
  const k = posKp.publicKey.toBase58();
  return tx.instructions.some(ix => ix.keys.some(m => m.isSigner && m.pubkey.toBase58() === k));
}

async function sendWithRetry(connection, tx, signersFn, tries = 3) {
  let lastErr = null;
  for (let i = 0; i < tries; i++) {
    try {
      const { blockhash, lastValidBlockHeight } = await connection.getLatestBlockhash("confirmed");
      tx.recentBlockhash = blockhash;
      tx.lastValidBlockHeight = lastValidBlockHeight;
      const signers = typeof signersFn === "function" ? signersFn(tx) : signersFn;
      tx.feePayer = signers[0].publicKey;
      tx.sign(...signers);
      const sig = await connection.sendRawTransaction(tx.serialize(), { skipPreflight: false, maxRetries: 3 });
      const conf = await connection.confirmTransaction({ signature: sig, blockhash, lastValidBlockHeight }, "confirmed");
      if (conf.value?.err) throw new Error(JSON.stringify(conf.value.err));
      return sig;
    } catch (e) {
      lastErr = e;
      if (i < tries - 1) await sleep(1800 * (i + 1));
    }
  }
  throw lastErr;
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
  if (!p) continue;
  const lo = Number(p.positionData.lowerBinId);
  const hi = Number(p.positionData.upperBinId);
  if (lo < minBin) minBin = lo;
  if (hi > maxBin) maxBin = hi;
  const xAmt = BigInt(p.positionData.totalXAmount || "0");
  const yAmt = BigInt(p.positionData.totalYAmount || "0");
  expectedTok += solIsX ? yAmt : xAmt;
  expectedSol += solIsX ? xAmt : yAmt;
}
const span = Number.isFinite(minBin) && maxBin > minBin ? (maxBin - minBin) : 60;
const tokenIsX = !solIsX;
// In Meteora DLMM: bins ABOVE activeBinId hold Token X; bins BELOW activeBinId hold Token Y.
const depositIsX = to === "ask" ? tokenIsX : solIsX;

function buildChunks(activeBinId, totalSpan) {
  const chunks = [];
  let rem = Math.max(1, totalSpan);
  let cursor = depositIsX ? activeBinId + 1 : activeBinId - 1;
  while (rem > 0) {
    const w = Math.min(MAX_BINS_PER_POS - 1, rem);
    const lo = depositIsX ? cursor : cursor - w;
    const hi = depositIsX ? cursor + w : cursor;
    chunks.push({ minBinId: lo, maxBinId: hi });
    cursor = depositIsX ? hi + 1 : lo - 1;
    rem -= (w + 1);
  }
  return chunks;
}

const previewChunks = buildChunks(active.binId, span);
if (dry) {
  out({
    ok: true, dryRun: true, mode: `flip-${to}`, pool, activeId: active.binId, span, strategy: "BidAsk",
    chunks: previewChunks,
    expectedTokenRaw: expectedTok.toString(), expectedSolLamports: expectedSol.toString(),
  });
  process.exit(0);
}

async function tokenBalance() {
  const accs = await connection.getParsedTokenAccountsByOwner(owner, { mint: new PublicKey(tokenMint) });
  let raw = 0n;
  for (const a of accs.value) raw += BigInt(a.account.data.parsed.info.tokenAmount.amount);
  return raw;
}

const tokBefore = await tokenBalance();
const solBefore = BigInt(await connection.getBalance(owner));
const closed = [];
for (let i = 0; i < positions.length; i++) {
  const p = positions[i];
  step("close", `Menutup posisi ${i + 1}/${positions.length} (${p.slice(0, 6)}…)…`);
  const r = child("close_position.mjs", ["--pool", pool, "--position", p]);
  closed.push({ position: p, ok: !!r?.ok, error: r?.error });
  if (!r?.ok) fail(`close ${p} failed: ${r?.error || "?"}`, { step: "close", closed });
}

let useRaw = 0n;
if (to === "ask") {
  step("balance", "Menunggu token hasil convert masuk ke wallet…");
  let tokAfter = await tokenBalance(), waited = 0;
  while (expectedTok > 0n && (tokAfter - tokBefore) * 100n < expectedTok * 90n && waited < 12) {
    await sleep(2000);
    waited++;
    tokAfter = await tokenBalance();
  }
  useRaw = tokAfter - tokBefore;
  if (useRaw <= 0n) useRaw = tokAfter < expectedTok ? tokAfter : expectedTok;
  if (useRaw <= 0n) fail("close nggak balikin token yang sudah ke-convert untuk di-flip ke BidAsk", { step: "reopen", closed });
} else {
  step("balance", "Menunggu SOL hasil close masuk ke wallet…");
  let solAfter = BigInt(await connection.getBalance(owner)), waited = 0;
  while (expectedSol > 0n && (solAfter - solBefore) * 100n < expectedSol * 85n && waited < 12) {
    await sleep(2000);
    waited++;
    solAfter = BigInt(await connection.getBalance(owner));
  }
  const reserve = 50_000_000n; // keep 0.05 SOL for rent + priority fees
  useRaw = solAfter - solBefore > reserve ? solAfter - solBefore - reserve : 0n;
  if (useRaw <= 0n) fail("SOL hasil close terlalu kecil untuk di-flip ke BidAsk", { step: "reopen", closed });
}

// Re-open with native Meteora StrategyType.BidAsk using exact same bin span
await lb.refetchStates();
const freshActive = await lb.getActiveBin();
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
    lastSig = await sendWithRetry(connection, tx, t => (needsPos(t, posKp) ? [signer, posKp] : [signer]));
  }
  step("opened", `BidAsk slice ${i + 1}/${chunks.length} terbuka!`, { hash: lastSig, ok: true });
  opened.push({ position: posKp.publicKey.toBase58(), minBinId: lo, maxBinId: hi, signature: lastSig });
}

out({ ok: true, mode: `flip-${to}`, strategy: "BidAsk", span, closed, positions: opened.map(x => x.position), opened });

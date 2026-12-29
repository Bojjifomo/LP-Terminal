// Close ladder positions of one pool, sell the token that came out back to SOL, and (re-entry) open the
// same ladder again at the current price. Works whether the price ran away above the ladder (all SOL)
// or has come into it (SOL + token): the token is simply whatever the wallet got on top of the SOL.
//
//   node reenter.mjs --pool P --positions A,B,C [--reopen --slices 5 --bottom 70 --top 0 --strategy spot]
//        [--sol N]            re-open with N SOL instead of everything that came back
//        [--maxloss 5]        refuse to sell the token if the swap pays more than this % under the pool price
//        [--dry-run --owner PK]   read positions, quote the sale, print the plan; sends nothing
//
// Without --reopen it is "close and swap to SOL". One JSON line on stdout. Needs the trading key (not --dry-run).
import { unsent, reopenBudget, rawFloor } from "./recovery.mjs";
import { planLadder } from "./ladder.mjs";
import { childResult, checkPrice, closeTogether } from "./safety.mjs";
import { createRequire } from "node:module";
import { execFileSync } from "node:child_process";
import { fileURLToPath } from "node:url";
import { writeSync } from "node:fs";
import path from "node:path";
import { loadSigner } from "./keys.mjs";
import { tradeConnection, rpcStats } from "./rpc.mjs";
import { sellToSol } from "./swap.mjs";

const require = createRequire(import.meta.url);
const DLMMmod = require("@meteora-ag/dlmm");
const { PublicKey, VersionedTransaction } = require("@solana/web3.js");
const DLMM = DLMMmod.default ?? DLMMmod;
const here = path.dirname(fileURLToPath(import.meta.url));
const WSOL = "So11111111111111111111111111111111111111112";
const arg = (n, d) => { const i = process.argv.indexOf(`--${n}`); return i > 0 ? process.argv[i + 1] : d; };
const flag = n => process.argv.includes(`--${n}`);
const out = o => writeSync(1,JSON.stringify({ ...o, rpc: rpcStats() }, (k, v) => (typeof v === "bigint" ? v.toString() : v)) + "\n");
let phase="prepare";
const fail = (error, extra) => {
  out(phase==="prepare" ? {...unsent(error,"prepare"),...extra} :
    {ok:false,sent:true,requiresAttention:true,status:"partial",stage:phase,error,...extra});
  process.exit(1);
};
process.once("uncaughtException",e=>{
  if (phase==="prepare") fail(e);
  const why=unsent(e,phase).error.replace(/\. Belum dikirim\.$/,"");    // a known reason, never the raw RPC text
  fail(`Periksa posisi dan saldo setelah ${phase} (${why})`);
});
function child(script,args) {
  try {
    return childResult(execFileSync("node",[path.join(here,script),...args],{encoding:"utf8",maxBuffer:1e8}),0);
  } catch(e) { return childResult(String(e.stdout || ""),e.status); }
}

const pool = arg("pool"), positions = (arg("positions") || "").split(",").filter(Boolean);
const reopen = flag("reopen"), dry = flag("dry-run"), maxLoss = Number(arg("maxloss", "5"));
if (!pool || !positions.length) fail("usage: --pool P --positions A,B [--reopen --slices 5 --bottom 70] [--maxloss 5] [--dry-run --owner PK]");
let signer = null, owner;
if (dry) { if (!arg("owner")) fail("--owner PUBKEY is needed for --dry-run"); owner = new PublicKey(arg("owner")); }
else { try { signer = loadSigner(); } catch (e) { fail("trading key: " + e.message); } if (!signer) fail("no trading key: set DLMM_PRIVATE_KEY in .env"); owner = signer.publicKey; }

const connection = tradeConnection();
const dlmm = await DLMM.create(connection, new PublicKey(pool));
const lb = dlmm.lbPair;
const solIsX = lb.tokenXMint.toBase58() === WSOL;
if (!solIsX && lb.tokenYMint.toBase58() !== WSOL) fail("not a SOL pool");
const tokenMint = (solIsX ? lb.tokenYMint : lb.tokenXMint).toBase58();
const active = await dlmm.getActiveBin();

// where each position stands now
const view = [];
// Resolve all positions against the chosen wallet and pair before the first close.
const owned = dry ? null : new Map((await dlmm.getPositionsByUserAndLbPair(owner))
  .userPositions.map(pos=>[String(pos.publicKey), pos]));
for (const p of positions) {
  const pos = owned ? owned.get(p) : await dlmm.getPosition(new PublicKey(p));
  if (!pos?.publicKey) fail("position not found: " + p);
  const d = pos.positionData;
  const tok = Number(solIsX ? d.totalYAmount : d.totalXAmount), solAmt = Number(solIsX ? d.totalXAmount : d.totalYAmount);
  view.push({ position: p, lo: d.lowerBinId, hi: d.upperBinId, inRange: d.lowerBinId <= active.binId && active.binId <= d.upperBinId,
    // Closing claims swap fees too, even when all principal is already SOL.
    rawExact:String(rawFloor(solIsX ? d.totalYAmount : d.totalXAmount) +
      rawFloor((solIsX ? d.feeY : d.feeX) ?? 0)), solLamports: solAmt, tokenRaw: tok, holdsToken: tok > 0 });
}

const tokenBalance = async () => {
  const r=await connection.getParsedTokenAccountsByOwner(owner,{mint:new PublicKey(tokenMint)});
  return {dec:r.value[0]?.account.data.parsed.info.tokenAmount.decimals || 0};
};

// SOL per whole token at the pool's active bin (pricePerToken is Y per X)
const poolPriceSol = () => { const p = Number(active.pricePerToken); return solIsX ? 1 / p : p; };
const MIN_REENTER_SWAP_LAMPORTS = (() => {
  const n = Number(process.env.SOLANA_REENTER_MIN_SWAP_LAMPORTS);
  return Number.isFinite(n) && n >= 0 && n <= 500_000_000 ? n : 15_000_000; // default 0.015 SOL (~$2)
})();
const estTokenLamports = raw => {
  const p = Number(active?.price);
  if (!(Number.isFinite(p) && p > 0)) return null;
  const v = Number(raw);
  if (!(Number.isFinite(v) && v >= 0)) return null;
  return solIsX ? v / p : v * p;
};
const isDustReenterToken = raw => {
  if (!reopen || MIN_REENTER_SWAP_LAMPORTS <= 0) return false;
  const lam = estTokenLamports(raw);
  return lam !== null && lam < MIN_REENTER_SWAP_LAMPORTS;
};

if (dry) {
  const held = view.reduce((a, v) => a + v.tokenRaw, 0);
  let sale = null;
  if (held > 0) {
    const { dec } = await tokenBalance();
    // `held` is in lamports of the mint's decimals only when the SDK reports raw amounts (it does)
    sale = { tokenRaw: held, ...(await sellToSol(tokenMint, String(Math.floor(held)), { connection, owner, maxLossPct: maxLoss, pool, dry: true })) };
  }
  out({ ok: true, mode: "dry-run", pool, activeId: active.binId, tokenMint, positions: view, sale, reopen });
  process.exit(0);
}

if (!(maxLoss>0 && maxLoss<=50) || new Set(positions).size!==positions.length) fail("Invalid close parameters");
const expected = view.reduce((a,v)=>a+BigInt(v.rawExact),0n);
const matchOld = flag("match-old") || !arg("bottom");
const oldMinLo = Math.min(...view.map(v => v.lo));
const oldMaxHi = Math.max(...view.map(v => v.hi));
const oldTotalBins = Number.isFinite(oldMinLo) && Number.isFinite(oldMaxHi) && oldMaxHi >= oldMinLo
  ? Math.max(2, oldMaxHi - oldMinLo + 1) : 60;
const dropForBins = (bins, step) => (1 - Math.pow(1 + step / 10000, -bins)) * 100;
const topOffsetBins = (arg("top") == null && matchOld && oldTotalBins >= 3) ? 1 : 0;
const reopenTop = arg("top") != null
  ? Number(arg("top", "0"))
  : (topOffsetBins ? Number(dropForBins(topOffsetBins, lb.binStep).toFixed(4)) : 0);
const reopenRange = matchOld
  ? Math.min(99, Math.max(reopenTop + 0.5, Number(dropForBins(topOffsetBins + oldTotalBins - 1, lb.binStep).toFixed(2))))
  : Number(arg("bottom", "70"));
const reqSlices = arg("slices") ? Number(arg("slices")) : view.length;
const reopenSlices = matchOld ? Math.max(1, Math.min(20, Math.max(reqSlices, Math.ceil(oldTotalBins / 70)))) : reqSlices;
const reopenStrategy = arg("strategy", "spot").toLowerCase();

let target;
if (reopen) {
  const slices = reopenSlices, top = reopenTop, range = reopenRange;
  if (!(Number.isInteger(slices) && slices>=1 && slices<=20 && top>=0 && range>top && range<100)
      || !["spot","bidask","curve"].includes(reopenStrategy))
    fail("Invalid ladder");
  target=planLadder({activeId:active.binId,binStep:lb.binStep,solIsX,lamports:1000000000n,slices,top,range,exact:false});
  if (!target.slices.length) fail("Invalid ladder");
  if (expected>0n && !isDustReenterToken(expected)) {
    const quote=await sellToSol(tokenMint,String(expected),{connection,owner,maxLossPct:maxLoss,pool,dry:true,guardPreview:true});
    if (!quote.ok) fail("No sale route",{error:"Rute swap belum tersedia dalam batas rugi. Posisi belum ditutup."});
  }
  await dlmm.refetchStates();
  checkPrice(active.binId,(await dlmm.getActiveBin()).binId,lb.binStep,3);
}
const closed = [];
let group;
try {
  group=await closeTogether(connection,dlmm,signer,positions.map(id=>owned.get(id)),async()=>{
    if (reopen) checkPrice(active.binId,(await dlmm.getActiveBin()).binId,lb.binStep,3);
  });
} catch(e) {
  if (!e.sent) fail(e);
  phase="close";
  fail("Close grup belum terverifikasi. Jangan kirim ulang.",{
    status:e.status || "confirmation_unknown",signatures:[e.signature].filter(Boolean)});
}
phase="close";
if (group) closed.push(group);
else for (const p of positions) {
  const r = child("close_position.mjs", ["--pool", pool, "--position", p]);
  closed.push({position:p,...r});
  if (!r?.ok) {
    if (closed.length===1 && r?.sent===false && r.retryable===true && !r.requiresAttention) {
      out(r);
      process.exit(1);
    }
    fail("Close belum lengkap. Periksa saldo.",{closed,
      leftover:{confirmed:closed.filter(c=>c.ok).map(c=>c.position),unverified:positions.slice(closed.length-1)}});
  }
}
phase="swap";
const gained = closed.reduce((a,r)=>a+BigInt(r.received?.[tokenMint] || 0),0n);
if (expected>0n && gained<=0n && !isDustReenterToken(expected)) fail("Missing confirmed proceeds",{closed,sent:true,status:"partial"});
let swap=null;
if (gained > 0n && isDustReenterToken(gained)) {
  swap = { ok: true, skipped: true, reason: "dust", tokenRaw: String(gained), estSol: Number((estTokenLamports(gained) || 0) / 1e9), netLamports: "0" };
} else if (gained > 0n) {
  // Jupiter, else straight into this pool; never more than --maxloss % under the pool price.
  let res;
  try {
    res = await sellToSol(tokenMint, gained.toString(), { connection, signer, owner, maxLossPct: maxLoss, pool });
  } catch (e) {
    // A split sale may have settled earlier pieces. Never present the initial
    // close credit as the current balance or use it to build a second sale.
    fail("Close selesai. Periksa hasil swap sebelum melanjutkan.", {
      closed, signatures:[e.signature].filter(Boolean), delivery:e.delivery,
      leftover:{mint:tokenMint,closeTokenRaw:String(gained),closeLamports:String(
        closed.reduce((sum,r)=>sum+BigInt(r.lamports),0n))}
    });
  }
  if (!res.ok) {
    const remaining=gained-BigInt(res.soldRaw || 0);
    fail("Incomplete conversion",{closed,swap:res,step:"swap",sent:true,status:"partial",
      leftover:{mint:tokenMint,pool,raw:String(remaining)}});
  }
  swap=res;
}
const net=closed.reduce((a,r)=>a+BigInt(r.lamports),0n)+BigInt(swap?.netLamports || 0);
const back=Number(net)/1e9;
if (!reopen) {
  out({ok:true, mode:"close-swap",closed,swap,solBack:back,tokenMint,expectedTokenRaw:String(expected)});
  process.exit(0);
}
phase="reopen";
const balance=BigInt(await connection.getBalance(owner,"confirmed"));
const available=reopenBudget(net,balance,target.slices);
const ask=arg("sol")?Number(arg("sol")):Number(available/1000000n)/1000;
if (!(ask>=0.01 && Number.isSafeInteger(Math.round(ask*1e9)) && BigInt(Math.round(ask*1e9))<=available))
  fail("SOL hasil close tidak cukup untuk deposit, rent dan biaya",{closed,swap,sent:true,status:"partial"});
// The old positions are closed and their token is sold. Stopping here because the price moved since the click
// would only leave the SOL idle, so the ladder opens at the price of now. open_ladder still refuses a jump
// during its own first slice. A refusal in which nothing was signed is planned again from a new price.
let opened;
for (let round=1; round<=3; round++) {
  if (round>1) await new Promise(r=>setTimeout(r,1500*(round-1)));
  await dlmm.refetchStates();
  const freshAfterClose = await dlmm.getActiveBin();
  opened = child("open_ladder.mjs", [
    "--reference-bin", String(freshAfterClose.binId),
    "--pool", pool,
    "--sol", String(ask),
    "--slices", String(reopenSlices),
    "--bottom", String(reopenRange),
    "--top", String(reopenTop),
    "--strategy", reopenStrategy,
    "--split",
  ]);
  if (!(opened?.ok===false && opened.sent===false && opened.retryable===true && !opened.requiresAttention
      && ["price_moved","expired","rpc_unavailable"].includes(opened.status))) break;
}
const landed = (opened?.results || []).filter(x => x && x.ok).length;
out({ ok: !!opened?.ok, mode: "reenter", matchedBins: matchOld ? oldTotalBins : undefined, closed, swap, sent:true, solBack: back, reopenSol: ask, opened, landedSlices: landed,
  ...(opened?.ok ? {} : { step: "reopen", error: (landed ? `re-opened ${landed} slice(s) only: ` : "re-open belum terverifikasi: ") + (opened?.error || "?") }),
  ...(!opened?.ok ? {status:"partial",requiresAttention:true} : {}) });
process.exit(opened?.ok ? 0 : 1);

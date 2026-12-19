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
import { childResult, checkPrice } from "./safety.mjs";
import { createRequire } from "node:module";
import { execFileSync } from "node:child_process";
import { fileURLToPath } from "node:url";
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
const out = o => process.stdout.write(JSON.stringify({ ...o, rpc: rpcStats() }, (k, v) => (typeof v === "bigint" ? v.toString() : v)) + "\n");
const fail = (error, extra) => { out({ ok: false, error, ...(extra || {}) }); process.exit(1); };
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
for (const p of positions) {
  const pos = await dlmm.getPosition(new PublicKey(p));
  if (!pos.publicKey) fail("position not found: " + p);
  const d = pos.positionData;
  const tok = Number(solIsX ? d.totalYAmount : d.totalXAmount), solAmt = Number(solIsX ? d.totalXAmount : d.totalYAmount);
  view.push({ position: p, lo: d.lowerBinId, hi: d.upperBinId, inRange: d.lowerBinId <= active.binId && active.binId <= d.upperBinId,
    rawExact:String(solIsX ? d.totalYAmount : d.totalXAmount), solLamports: solAmt, tokenRaw: tok, holdsToken: tok > 0 });
}

const tokenBalance = async () => {
  const r=await connection.getParsedTokenAccountsByOwner(owner,{mint:new PublicKey(tokenMint)});
  return {dec:r.value[0]?.account.data.parsed.info.tokenAmount.decimals || 0};
};

// SOL per whole token at the pool's active bin (pricePerToken is Y per X)
const poolPriceSol = () => { const p = Number(active.pricePerToken); return solIsX ? 1 / p : p; };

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
const closed = [];
for (const p of positions) {
  const r = child("close_position.mjs", ["--pool", pool, "--position", p]);
  closed.push({position:p,...r});
  if (!r?.ok) { out({ ok: false, step: "close", error: `close ${p} failed: ${r?.error || "?"}`, closed }); process.exit(1); }
}
const expected = view.reduce((a,v)=>a+BigInt(v.rawExact),0n);
const gained = closed.reduce((a,r)=>a+BigInt(r.received?.[tokenMint] || 0),0n);
if (expected>0n && gained<=0n) fail("Missing confirmed proceeds",{closed,sent:true,status:"partial"});
let swap=null;
if (gained > 0n) {
  // Jupiter, else straight into this pool; never more than --maxloss % under the pool price.
  const res = await sellToSol(tokenMint, gained.toString(), { connection, signer, owner, maxLossPct: maxLoss, pool });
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
const available=(net-BigInt(positions.length)*41900000n)*999n/1000n;
const ask=arg("sol")?Number(arg("sol")):Number(available/1000000n)/1000;
if (!(ask>=0.01 && Number.isSafeInteger(Math.round(ask*1e9)) && BigInt(Math.round(ask*1e9))<=available))
  fail("Reopen exceeds proceeds",{closed,swap,sent:true,status:"partial"});
await dlmm.refetchStates();
checkPrice(active.binId,(await dlmm.getActiveBin()).binId,lb.binStep,3);
const opened = child("open_ladder.mjs", ["--reference-bin",String(active.binId),"--pool", pool, "--sol", String(ask), "--slices", arg("slices", "5"), "--bottom", arg("bottom", "70"),
  "--top", arg("top", "0"), "--strategy", arg("strategy", "spot")]);
const landed = (opened?.results || []).filter(x => x && x.ok).length;
out({ ok: !!opened?.ok, mode: "reenter", closed, swap, sent:true, solBack: back, reopenSol: ask, opened, landedSlices: landed,
  ...(opened?.ok ? {} : { step: "reopen", error: (landed ? `re-opened ${landed} slice(s) only: ` : "re-open failed, the SOL is in the wallet: ") + (opened?.error || "?") }),
  ...(!opened?.ok ? {status:"partial",requiresAttention:true} : {}) });
process.exit(opened?.ok ? 0 : 1);

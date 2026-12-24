// Asks the chain whether a wallet could open a DLMM Pro position right now.
// Needs a public address only: nothing here can sign, and nothing is ever sent.
//
// stdin:  {"wallet","pool","inverted":bool,"ranges":[{"topPct","bottomPct","quote":"1.23"}]}
// stdout: one JSON line {ok, dryRun:true, open:{ok,...}, deposit:{ok,...}, plan, rentSol}
import { Connection, Keypair, PublicKey, TransactionMessage, VersionedTransaction } from "@solana/web3.js";
import BN from "bn.js";
import { pathToFileURL } from "node:url";

const LOG_BASE = Math.log(1.0001);

// Raw decimal string -> smallest units, without floating point.
export function units(text, decimals) {
  const m = /^(\d+)(?:\.(\d+))?$/.exec(String(text));
  if (!m) throw Error("Jumlah nggak valid");
  return new BN(m[1] + (m[2] || "").slice(0, decimals).padEnd(decimals, "0"));
}

// Percent below the token's price -> usable ticks on the quote side only.
// Normal pool (quote is Y): ranges sit below the current tick. Inverted (quote is X): above it.
export function tickRange({ topPct, bottomPct }, current, spacing, inverted) {
  if (!(topPct >= 0 && bottomPct > topPct && bottomPct < 100)) throw Error("Range nggak valid");
  const near = -Math.log(1 - topPct / 100) / LOG_BASE, far = -Math.log(1 - bottomPct / 100) / LOG_BASE;
  const snap = (x, up) => (up ? Math.ceil(x / spacing) : Math.floor(x / spacing)) * spacing;
  let lo, hi;
  if (inverted) {
    lo = Math.max(snap(current + near, true), snap(current + 1, true));
    hi = Math.max(lo + spacing, snap(current + far, true));
  } else {
    hi = Math.min(snap(current - near, false), snap(current, false));
    lo = Math.min(hi - spacing, snap(current - far, false));
  }
  return { tickLowerId: lo, tickUpperId: hi };
}

// Program errors come back as numbers or as log lines. Say what they mean for the person.
export function explain(err, logs = []) {
  const text = logs.join("\n");
  const name = /Error Code: (\w+)/.exec(text)?.[1] || null;
  if (name === "InvalidActivationAccess") return { code: name, kind: "access", text: "Pool ini nolak deposit dari wallet ini (belum dibuka untuk umum)." };
  if (/insufficient (lamports|funds)/i.test(text) || JSON.stringify(err).includes("InsufficientFunds")) return { code: name || "InsufficientFunds", kind: "funds", text: "Saldo wallet nggak cukup buat simulasi ini." };
  if (JSON.stringify(err).includes("AccountNotFound")) return { code: "AccountNotFound", kind: "funds", text: "Wallet ini belum punya SOL sama sekali." };
  return { code: name || JSON.stringify(err), kind: "program", text: "Program DLMM Pro nolak: " + (name || JSON.stringify(err)) };
}

async function simulate(connection, payer, instructions) {
  const message = new TransactionMessage({ payerKey: payer, recentBlockhash: PublicKey.default.toBase58(), instructions }).compileToV0Message();
  let tx = new VersionedTransaction(message);
  try { tx.serialize(); } catch { return { ok: false, kind: "size", text: "Transaksinya kepanjangan buat satu kali simulasi. Kurangi jumlah slice." }; }
  const { value } = await connection.simulateTransaction(tx, { sigVerify: false, replaceRecentBlockhash: true, commitment: "confirmed" });
  return value.err ? { ok: false, ...explain(value.err, value.logs || []) } : { ok: true, units: value.unitsConsumed ?? null };
}

async function main() {
  let raw = "";
  for await (const c of process.stdin) raw += c;
  const input = JSON.parse(raw);
  const { DlmmProClient, getLiquidityFromAmounts, liquidityBitmap } = await import("@meteora-ag/dlmm-pro-sdk");
  const { getMint } = await import("@solana/spl-token");
  const connection = new Connection(process.env.DLMM_PRO_SIM_RPC, "confirmed");
  const client = new DlmmProClient(connection);
  const wallet = new PublicKey(input.wallet), pool = new PublicKey(input.pool);
  const state = await client.state.fetchPool(pool);
  const quoteMint = input.inverted ? state.tokenXMint : state.tokenYMint;
  const quoteInfo = await connection.getAccountInfo(quoteMint);
  const { decimals } = await getMint(connection, quoteMint, "confirmed", quoteInfo.owner);
  const amounts = input.ranges.map(r => units(r.quote, decimals));
  const tickRanges = input.ranges.map(r => tickRange(r, state.tickCurrentId, state.tickSpacing, input.inverted));
  // A throwaway mint address: the program needs one, the key is never used to sign.
  const nft = Keypair.generate().publicKey;
  const opened = await client.position.openPosition({ pool, owner: wallet, payer: wallet, nftMint: nft, tickRanges });
  const open = await simulate(connection, wallet, opened.tx.instructions);
  const plan = tickRanges.map((r, i) => ({ ...r, quote: input.ranges[i].quote }));
  if (!open.ok) return { ok: true, dryRun: true, open, deposit: null, plan };

  const zero = new BN(0), total = amounts.reduce((a, b) => a.add(b), zero);
  const liquidities = tickRanges.map((r, i) => getLiquidityFromAmounts({
    maxTokenX: input.inverted ? amounts[i] : zero, maxTokenY: input.inverted ? zero : amounts[i],
    tickLowerId: r.tickLowerId, tickUpperId: r.tickUpperId, tickCurrentId: state.tickCurrentId, currentSqrtPrice: state.sqrtPrice,
  }));
  const added = await client.position.addLiquidity({
    pool, nftMint: nft, owner: wallet, signer: wallet, tokenXMint: state.tokenXMint, tokenYMint: state.tokenYMint, tickRanges,
    parameters: { maxAmountX: input.inverted ? total : zero, maxAmountY: input.inverted ? zero : total,
      expectedLayoutVersion: null, bitmap: liquidityBitmap(tickRanges.map((_, i) => i)), liquidities },
  });
  const deposit = await simulate(connection, wallet, [...opened.tx.instructions, ...added.tx.instructions]);
  return { ok: true, dryRun: true, open, deposit, plan };
}

if (import.meta.url === pathToFileURL(process.argv[1] || "").href) {
  main().then(r => console.log(JSON.stringify(r)), e => {
    // The RPC URL can hold an API key: never print it.
    const rpc = process.env.DLMM_PRO_SIM_RPC || "";
    let msg = String(e?.message || e);
    if (rpc) msg = msg.split(rpc).join("RPC");
    msg = msg.replace(/https?:\/\/\S+/g, "RPC").slice(0, 240);
    console.log(JSON.stringify({ ok: false, dryRun: true, sent: false, retryable: true, error: msg }));
  });
}

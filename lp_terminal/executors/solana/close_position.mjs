// Close one Meteora DLMM position: remove 100% liquidity, claim fees, close the account.
//
//   node close_position.mjs --pool <POOL> --position <POSITION> [--dry-run] [--owner <PUBKEY>]
//   node close_position.mjs --pool <POOL> --position <POSITION> --build --owner <PUBKEY>
//        --build prints {"ok", "txs": [base64]} unsigned, for a wallet (Phantom) to sign and send.
//
// env: SOLANA_RPC_URL (required), DLMM_PRIVATE_KEY or DLMM_KEYPAIR (required unless --dry-run / --build).
// Sending prints one JSON line at the end: {"ok", "position", "signatures": [...]}.
// --dry-run builds the transactions and simulates them without signing or sending.
// Leftover memecoin from the range is NOT swapped to SOL here; sell it yourself (spec: leftovers cost -3.93 SOL).
import { unsent } from "./recovery.mjs";
import { sendOnce, proceeds } from "./safety.mjs";
import { createRequire } from "node:module";
import { loadSigner } from "./keys.mjs";
import { connectionFor, rpcStats } from "./rpc.mjs";

// The SDK's ESM build has a broken directory import; its CommonJS build loads fine.
const require = createRequire(import.meta.url);
const DLMMmod = require("@meteora-ag/dlmm");
const { Connection, Keypair, PublicKey, ComputeBudgetProgram } = require("@solana/web3.js");
const BN = require("bn.js");
const DLMM = DLMMmod.default ?? DLMMmod;
const PRIORITY_FEE = (() => {
  const n = Number(process.env.SOLANA_PRIORITY_FEE);
  return Number.isFinite(n) && n >= 10_000 && n <= 2_000_000 ? Math.round(n) : 150_000;
})();

function arg(name) {
  const i = process.argv.indexOf(`--${name}`);
  return i > 0 ? process.argv[i + 1] : undefined;
}

const pool = arg("pool");
const positionAddr = arg("position");
const build = process.argv.includes("--build");
const dryRun = process.argv.includes("--dry-run") || build;
const rpc = process.env.SOLANA_RPC_URL || (build ? "https://api.mainnet-beta.solana.com" : undefined);
if (!pool || !positionAddr || !rpc) {
  console.error("usage: SOLANA_RPC_URL=... node close_position.mjs --pool P --position X [--dry-run] [--owner PUBKEY]");
  process.exit(2);
}

const signer = build ? null : loadSigner();
const owner = signer ? signer.publicKey : arg("owner") ? new PublicKey(arg("owner")) : null;
if (!owner) {
  console.error("need DLMM_PRIVATE_KEY / DLMM_KEYPAIR (or --owner with --dry-run)");
  process.exit(2);
}
if (!dryRun && !signer) {
  console.error("DLMM_PRIVATE_KEY / DLMM_KEYPAIR is required to send");
  process.exit(2);
}

let started=false;
if (!dryRun) process.once("uncaughtException", e=>{
  console.log(JSON.stringify(started ? {ok:false,requiresAttention:true,status:"confirmation_unknown"} : unsent(e,"close")));
  process.exit(1);
});
const connection = connectionFor(rpc);  // counts requests (rpc stats in the JSON output)
const dlmm = await DLMM.create(connection, new PublicKey(pool));
const position = await dlmm.getPosition(new PublicKey(positionAddr));
if (!position.publicKey) throw new Error("position not found");
const { lowerBinId, upperBinId } = position.positionData;

const txs = await dlmm.removeLiquidity({
  user: owner,
  position: new PublicKey(positionAddr),
  fromBinId: lowerBinId,
  toBinId: upperBinId,
  bps: new BN(10_000),
  shouldClaimAndClose: true,
});

if (!txs.length) throw Error("Missing close transactions");
if (build) {
  // Built one after another by the wallet; each gets a fresh blockhash and a simulation.
  const out = [];
  for (const tx of txs) {
    tx.feePayer = owner;
    tx.recentBlockhash = (await connection.getLatestBlockhash("confirmed")).blockhash;
    const sim = await connection.simulateTransaction(tx);
    out.push({ simulate: sim.value.err ? { err: sim.value.err } : "ok",
      tx: tx.serialize({ requireAllSignatures: false, verifySignatures: false }).toString("base64") });
  }
  process.stdout.write(JSON.stringify({ rpc: rpcStats(), ok: out.every(o => o.simulate === "ok"), position: positionAddr, bins: [lowerBinId, upperBinId], txs: out }) + "\n");
  process.exit(0);
}
// A wide position closes in several transactions. One that failed before it was sent (an RPC that has not seen
// the previous one yet) is signed again, 3 tries at most. After sending, or past the entry gate, never.
async function sendClose(tx) {
  for (let attempt=1;;attempt++) {
    try { return await sendOnce(connection, tx, [signer], "close_position"); }
    catch (e) {
      if (e.sent || attempt===3 || e.message==="Preflight expired") throw e;
      await new Promise(r=>setTimeout(r,1500*attempt));
    }
  }
}
const sigs = [], received = {};
let net = 0n;
console.log(`position ${positionAddr} bins ${lowerBinId}..${upperBinId}: ${txs.length} tx(s)`);
for (const [i, tx] of txs.entries()) {
  if (dryRun) {
    tx.feePayer = owner;
    tx.recentBlockhash = (await connection.getLatestBlockhash()).blockhash;
    const sim = await connection.simulateTransaction(tx);
    const err = sim.value.err;
    console.log(`  tx ${i + 1}: simulate ${err ? "ERROR " + JSON.stringify(err) : "ok"} (${tx.instructions.length} ix)`);
    if (err) process.exitCode = 1;
  } else {
    try {
      if (ComputeBudgetProgram?.setComputeUnitPrice && Array.isArray(tx.instructions) &&
          !tx.instructions.some(ix => ix.programId?.equals?.(ComputeBudgetProgram.programId) && ix.data?.[0] === 3)) {
        tx.instructions.unshift(ComputeBudgetProgram.setComputeUnitPrice({ microLamports: PRIORITY_FEE }));
      }
      started=true;
      const sig = await sendClose(tx);
      console.log(`  tx ${i + 1}: ${sig}`);
      sigs.push(sig);
      const delta = await proceeds(connection, sig, owner, i===txs.length-1?[positionAddr]:[]);
      net += delta.lamports;
      for (const [mint, amount] of Object.entries(delta.tokens))
        received[mint] = String(BigInt(received[mint] || 0) + amount);
    } catch (e) {
      if (!sigs.length && !e.sent) {
        console.log(JSON.stringify(unsent(e,"close")));
        process.exit(1);
      }
      process.stdout.write(JSON.stringify({ rpc: rpcStats(), ok: false, position: positionAddr, signatures: [...new Set([...sigs,e.signature].filter(Boolean))], sent:true, requiresAttention:true, status:e.status || "confirmation_unknown", 
        error:"Check transaction receipts"+(e.sent ? "" : ` (${unsent(e,"close").error})`) }) + "\n");
      process.exit(1);
    }
  }
}
if (!dryRun) process.stdout.write(JSON.stringify({ rpc: rpcStats(), ok: true, position: positionAddr, signatures: sigs, received, lamports:String(net) }) + "\n");

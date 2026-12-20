// Claim accrued swap fees from one Meteora DLMM position WITHOUT removing liquidity or closing it.
//
//   node claim_fee.mjs --pool <POOL> --position <POSITION> [--dry-run] [--owner <PUBKEY>]
//
// env: SOLANA_RPC_URL (required), DLMM_PRIVATE_KEY or DLMM_KEYPAIR (required unless --dry-run).
// Prints one JSON line at the end: {"ok", "position", "signatures": [...]}.
import { unsent } from "./recovery.mjs";
import { sendOnce, proceeds } from "./safety.mjs";
import { createRequire } from "node:module";
import { loadSigner } from "./keys.mjs";
import { connectionFor, rpcStats } from "./rpc.mjs";

const require = createRequire(import.meta.url);
const DLMMmod = require("@meteora-ag/dlmm");
const { PublicKey } = require("@solana/web3.js");
const DLMM = DLMMmod.default ?? DLMMmod;

function arg(name) {
  const i = process.argv.indexOf(`--${name}`);
  return i > 0 ? process.argv[i + 1] : undefined;
}

const pool = arg("pool");
const positionAddr = arg("position");
const dryRun = process.argv.includes("--dry-run");
const rpc = process.env.SOLANA_RPC_URL;
if (!pool || !positionAddr || !rpc) {
  console.error("usage: SOLANA_RPC_URL=... node claim_fee.mjs --pool P --position X [--dry-run] [--owner PUBKEY]");
  process.exit(2);
}

let started=false;
if (!dryRun) process.once("uncaughtException", error=>{
  console.log(JSON.stringify(started ? {ok:false,requiresAttention:true,status:"confirmation_unknown"}
                                    : unsent(error,"claim")));
  process.exit(1);
});
const signer = dryRun ? null : loadSigner();
const owner = signer ? signer.publicKey : arg("owner") ? new PublicKey(arg("owner")) : null;
if (!owner) {
  console.error("need DLMM_PRIVATE_KEY / DLMM_KEYPAIR (or --owner with --dry-run)");
  process.exit(2);
}

const connection = connectionFor(rpc);
const dlmm = await DLMM.create(connection, new PublicKey(pool));
const position = await dlmm.getPosition(new PublicKey(positionAddr));
if (!position || !position.publicKey) throw new Error("position not found");

// DLMM 1.9.14 rejects fee-free positions instead of returning an empty
// transaction list. Check both raw BN amounts, independent of range and USD.
const data = position.positionData;
if (String(data.owner)!==String(owner)) throw Error("position not found");
if (DLMMmod.isPositionNoFee?.(data) ?? (data.feeX?.isZero() && data.feeY?.isZero())) {
  console.log(JSON.stringify({rpc:rpcStats(),ok:true,noop:true,sent:false,dryRun,
    position:positionAddr,signatures:[],received:{},note:"Tidak ada fee di slice ini."}));
  process.exit(0);
}
const txOrTxs = await dlmm.claimSwapFee({ owner, position });
const txs = Array.isArray(txOrTxs) ? txOrTxs : txOrTxs ? [txOrTxs] : [];
if (!txs.length) {
  console.log(JSON.stringify({rpc:rpcStats(),ok:false,sent:false,retryable:true,stage:"claim",
    position:positionAddr,error:"Fee terdeteksi tetapi transaksi claim tidak terbentuk. Belum dikirim."}));
  process.exit(1);
}

const sigs = [], received = {};
let net = 0n;
for (const tx of txs) {
  if (dryRun) {
    tx.feePayer = owner;
    tx.recentBlockhash = (await connection.getLatestBlockhash()).blockhash;
    const sim = await connection.simulateTransaction(tx);
    if (sim.value.err) {
      process.stdout.write(JSON.stringify({ rpc: rpcStats(), ok: false, dryRun: true, position: positionAddr, error: JSON.stringify(sim.value.err) }) + "\n");
      process.exit(1);
    }
  } else {
    try {
      started=true;
      const sig = await sendOnce(connection, tx, [signer], "claim_fee");
      sigs.push(sig);
      const delta = await proceeds(connection, sig, owner);
      net += delta.lamports;
      for (const [mint, amount] of Object.entries(delta.tokens))
        received[mint] = String(BigInt(received[mint] || 0) + amount);
    } catch (e) {
      if (!sigs.length && !e.sent) {
        console.log(JSON.stringify(unsent(e,"claim")));
        process.exit(1);
      }
      process.stdout.write(JSON.stringify({ rpc: rpcStats(), ok: false, position: positionAddr, signatures: [...new Set([...sigs,e.signature].filter(Boolean))], sent:true, requiresAttention:true, status:e.status || "confirmation_unknown", error:"Check transaction receipts" }) + "\n");
      process.exit(1);
    }
  }
}
process.stdout.write(JSON.stringify({ rpc: rpcStats(), ok: true, dryRun, position: positionAddr, signatures: sigs, received, lamports:String(net) }) + "\n");

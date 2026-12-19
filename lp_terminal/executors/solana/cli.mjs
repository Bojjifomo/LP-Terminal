// Solana DLMM + Jupiter executor CLI for LP Terminal.
// Invoked by lp_terminal/adapters/solana/adapter.py in LIVE mode.
// Supports: swap (Jupiter -> USDC), claim, close, closeswap, reenter, flip, open.
import process from "node:process";

const args = {};
for (let i = 2; i < process.argv.length; i++) {
  if (process.argv[i].startsWith("--")) {
    const k = process.argv[i].slice(2);
    const nxt = process.argv[i + 1];
    if (nxt && !nxt.startsWith("--")) { args[k] = nxt; i++; }
    else args[k] = true;
  }
}

const done = obj => process.stdout.write(JSON.stringify(obj) + "\n");
const progress = msg => process.stderr.write(msg + "\n");

async function main() {
  const action = String(args.action || "");
  const params = args.params ? JSON.parse(args.params) : {};
  const pk = (process.env.SOLANA_PRIVATE_KEY || "").trim();
  if (!pk) {
    done({ ok: false, error: "SOLANA_PRIVATE_KEY belum diisi di .env" });
    return;
  }
  progress(`Solana executor: ${action} (${params.symbol || params.token || params.pool || ""})`);
  // Dynamic import so offline/practice environments do not fail before npm install
  let web3, bs58;
  try {
    web3 = await import("@solana/web3.js");
    bs58 = (await import("bs58")).default;
  } catch {
    done({ ok: false, error: "Dependensi Solana belum terinstall: jalankan `cd lp_terminal/executors/solana && npm install`" });
    return;
  }
  const sleep = ms => new Promise(r => setTimeout(r, ms));
  const resilientFetch = async (input, init, maxTries = 4) => {
    let lastErr;
    for (let attempt = 0; attempt < maxTries; attempt++) {
      try {
        let reqInit = init;
        if (attempt > 0) {
          const hdrs = new Headers(init?.headers || {});
          hdrs.set("connection", "close");
          reqInit = { ...(init || {}), headers: hdrs };
        }
        return await fetch(input, reqInit);
      } catch (err) {
        lastErr = err;
        const msg = `${err?.code || ""} ${err?.cause?.code || ""} ${err?.message || ""} ${err?.cause?.message || ""}`;
        if (attempt + 1 >= maxTries || !/GOAWAY|fetch failed|UND_ERR_|ECONNRESET|ETIMEDOUT|socket hang up/i.test(msg)) throw err;
        await sleep(250 * (2 ** attempt));
      }
    }
    throw lastErr;
  };
  const rpc = process.env.SOLANA_RPC_URL || (process.env.HELIUS_API_KEY ? `https://mainnet.helius-rpc.com/?api-key=${process.env.HELIUS_API_KEY}` : "https://api.mainnet-beta.solana.com");
  const conn = new web3.Connection(rpc, { commitment: "confirmed", fetch: resilientFetch });
  const kp = web3.Keypair.fromSecretKey(pk.startsWith("[") ? Uint8Array.from(JSON.parse(pk)) : bs58.decode(pk));

  if (action === "swap") {
    const USDC = "EPjFWdd5AufqSSqeM2qN1xzybapC8G4wEGGkZwyTDt1v";
    const {submit,proceeds}=await import("../../../dlmm_terminal/executor/safety.mjs");
    const started=Date.now();
    const slipBps = Math.max(1, Math.round(Number(params.slippage || 1) * 100));
    progress(`quote Jupiter ${params.token} → USDC (slippage ${slipBps} bps)…`);
    const qRes = await resilientFetch(`https://lite-api.jup.ag/swap/v1/quote?inputMint=${params.token}&outputMint=${USDC}&amount=${params.amountRaw}&slippageBps=${slipBps}`);
    const quote = await qRes.json();
    if (!quote || !quote.outAmount) throw new Error(quote?.error || "Jupiter: no route");
    progress(`build tx Jupiter…`);
    const sRes = await resilientFetch("https://lite-api.jup.ag/swap/v1/swap", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ quoteResponse: quote, userPublicKey: kp.publicKey.toBase58(), wrapAndUnwrapSol: true, dynamicComputeUnitLimit: true, prioritizationFeeLamports: "auto" }),
    });
    const swapData = await sRes.json();
    if (!swapData?.swapTransaction) throw new Error(swapData?.error || "Jupiter: failed to build tx");
    const tx = web3.VersionedTransaction.deserialize(Buffer.from(swapData.swapTransaction, "base64"));
    tx.sign([kp]);
    progress(`kirim tx ke Solana RPC…`);
    if (!(slipBps<=500 && Date.now()-started<=15000 && BigInt(quote.otherAmountThreshold)>0n))
      throw Error("Stale or unbounded quote");
    const sig=await submit(conn,tx,{blockhash:tx.message.recentBlockhash,
      lastValidBlockHeight:swapData.lastValidBlockHeight},"swap");
    const received=(await proceeds(conn,sig,kp.publicKey)).tokens[USDC];
    if (!(received>=BigInt(quote.otherAmountThreshold))) throw Error("Verify proceeds");
    done({ok:true,hash:sig,received:String(received),route:"Jupiter → USDC"});
    return;
  }

  done({ ok: false, error: `Aksi Solana '${action}' membutuhkan Meteora DLMM SDK live flow (siap diperluas di executors/solana/cli.mjs)` });
}

main().catch(e => done({ ok: false, requiresAttention:true, error:"Swap not verified" }));

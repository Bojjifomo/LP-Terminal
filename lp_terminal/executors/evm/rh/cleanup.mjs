// Sell leftover tokens in the wallet to USDG / ETH, each through the pool given for it.
//   node cleanup.mjs --tokens '[{"token":"0x..","pool":"0x..","valueUsd":12.3}]' [--minusd 1] [--maxloss 5] [--dry-run --owner 0x..]
// The list comes from RH Terminal (tokens it has seen in your ladders, each with its deepest
// USDG/ETH pool). USDG, ETH and WETH are never sold. A token worth less than --minusd is left.
import { args, done, fail, pickTradeProvider, loadSigner, balanceOf, USDG, WETH, ZERO } from "./lib.mjs";
import { sellToken } from "./swap.mjs";
import { provenUnsent, signedSales } from "../sale.mjs";

const a = args();
try {
  const dry = !!a["dry-run"];
  const signer = dry ? null : loadSigner((await pickTradeProvider()));
  if (!dry && !signer) throw new Error("no RH_PRIVATE_KEY in .env");
  const owner = dry ? String(a.owner || "") : signer.address;
  const list = JSON.parse(a.tokens || "[]");
  const min = Number(a.minusd || 1);
  const res = [];
  let failed = 0, sold = 0;
  for (const t of list) {
    const tok = String(t.token).toLowerCase();
    if ([USDG, WETH, ZERO].includes(tok)) continue;
    if ((t.valueUsd || 0) < min) { res.push({ token: tok, symbol: t.symbol, status: `skip: < $${min}` }); continue; }
    const before = signedSales();
    try {
      const bal = await balanceOf(signer ? signer.provider : (await pickTradeProvider()), tok, owner);
      if (bal === 0n) { res.push({ token: tok, symbol: t.symbol, status: "empty" }); continue; }
      const s = await sellToken({ signer, owner, pool: String(t.pool).toLowerCase(), amount: bal, maxLossPct: Number(a.maxloss || 5), dry });
      const whole = dry || (!s.partial && !(s.left > 0n) && s.received > 0n);
      if (!whole) failed++;
      if (s.hash) sold++;
      res.push({ token: tok, symbol: t.symbol, status: dry ? "would sell" : whole ? "sold" : "sold in part", hash: s.hash, received: s.received, note: s.note });
    } catch (e) {
      failed++;
      res.push({ token: tok, symbol: t.symbol, hash: e.hash, status: "failed: " + String(e.message || e).slice(0, 160) });
      if (!dry && !provenUnsent(e, before)) {
        // This sale may still land. Nothing else is signed until someone has looked.
        done({ ok: false, stage: "cleanup", status: "confirmation_unknown", sent: true, requiresAttention: true, tokens: res,
          error: `Hasil jual ${t.symbol || tok.slice(0, 8)} belum pasti. Cek wallet dulu, sisanya belum dijual.` });
        process.exit(1);
      }
    }
  }
  if (!failed || dry) done({ ok: true, dryRun: dry, tokens: res });
  else {
    const names = res.filter(r => /^(failed|sold in part)/.test(r.status)).map(r => r.symbol || r.token.slice(0, 8)).join(", ");
    done({ ok: false, stage: "cleanup", tokens: res, error: `Belum kejual semua: ${names}. Token masih di wallet.`,
      ...(sold ? { status: "partial", sent: true, requiresAttention: true } : { sent: false, retryable: true }) });
    process.exitCode = 1;
  }
} catch (e) { fail(e); }

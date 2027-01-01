// Close + swap, re-entry, or mirrored Bid-Ask flip for the slices of one ladder on Robinhood Chain.
//   node reenter.mjs --ids 1,2,3 [--maxloss 5] [--reopen --same | --reopen --slices 5 --top 0 --bottom 60 | --flip ask|bid] [--dry-run --owner 0x..]
import { checkTick } from "../safety.mjs";
import { args, done, fail, pickTradeProvider, loadSigner, quoteSide, slot0, planLadder, planSame, openCalldata, approvalTxs, sendTx,
  deadline, mintedIds, positionInfo, positionAmounts, waitForBalance, POSITION_MANAGER, ZERO } from "./lib.mjs";
import { closePositions } from "./close.mjs";
import { sellToken } from "./swap.mjs";

const a = args();
const out = { ok: false, steps: [] };
const shape = n => ({ slices: Number(a.slices || n), top: Number(a.top || 0), bottom: Math.abs(Number(a.bottom || 60)) });
try {
  const dry = !!a["dry-run"];
  const flipTo = a.flip ? String(a.flip).toLowerCase() : null;
  if (flipTo && flipTo !== "ask" && flipTo !== "bid") throw new Error("--flip ask or bid");
  const signer = dry ? null : loadSigner((await pickTradeProvider()));
  if (!dry && !signer) throw new Error("no RH_PRIVATE_KEY in .env");
  const owner = (dry ? String(a.owner || "") : signer.address).toLowerCase();
  const ids = String(a.ids || "").split(",").filter(Boolean).map(x => BigInt(x));
  if (!ids.length) throw new Error("--ids required");

  if (dry) {
    const pr = await pickTradeProvider();
    const ps = await Promise.all(ids.map(id => positionInfo(pr, id)));
    const pools = [...new Set(ps.map(p => p.poolId))];
    if (pools.length !== 1) throw new Error("re-entry works on one ladder (one pool) at a time");
    const key = ps[0].key, q = quoteSide(key);
    if (q === null) throw new Error("pool has no USDG / ETH side");
    out.step = "close";
    const c = await closePositions({ ids, dry: true, owner });
    out.steps.push({ step: "close", simulated: c.tx.simulated });
    const s0 = await slot0(pr, pools[0]);
    let qAmt = 0n, tAmt = 0n;
    for (const p of ps) {
      const am = positionAmounts(p, s0.sqrtPriceX96);
      qAmt += q === 0 ? am.amount0 : am.amount1;
      tAmt += q === 0 ? am.amount1 : am.amount0;
    }
    out.expected = { quote: qAmt, token: tAmt };
    if (flipTo) {
      out.steps.push({ step: "swap", skipped: "flip: token nggak dijual" });
      const depC0 = flipTo === "ask" ? q !== 0 : q === 0;
      const plan = planSame(key, s0.tick, 10n ** 30n, depC0, ps);
      out.ranges = plan.slices.map(x => [x.tickLower, x.tickUpper]);
      out.steps.push({ step: "reopen", planned: plan.slices.length, note: `flip → ${flipTo} ${plan.slices.length} slice (mirrored bid-ask 1:2:...:n)` });
    } else {
      out.steps.push({ step: "swap", skipped: tAmt === 0n ? "nggak ada token (ladder belum pernah kena harga)" : "jual token yang keluar" });
      if (a.reopen) {
        const plan = a.same ? planSame(key, s0.tick, 10n ** 30n, q === 0, ps) : planLadder(key, s0.tick, qAmt, q === 0, shape(ids.length));
        out.steps.push({ step: "reopen", planned: plan.slices.length, note: a.same ? `ladder baru ${plan.slices.length} slice, bentuk sama`
          : `ladder baru ${plan.slices.length} slice, harga → −${plan.realEnd.toFixed(1)}%` });
      }
    }
    delete out.step;
    done({ ...out, ok: true, dryRun: true, note: "simulasi close lolos; flip / buka ulang dihitung dari harga sekarang" });
    process.exit(0);
  }

  out.step = "close";
  const c = await closePositions({ ids, owner, signer, expectedPool:a.pool, reentry:true });
  out.steps.push({ step: "close", hash: c.tx.hash });
  const keys = [...new Map(c.positions.map(p => [p.poolId, p.key])).entries()];
  if (keys.length !== 1) throw new Error("re-entry works on one ladder (one pool) at a time");
  const [poolId, key] = keys[0];
  const q = quoteSide(key);
  if (q === null) throw new Error("pool has no USDG / ETH side");
  const quote = q === 0 ? key.currency0 : key.currency1, token = q === 0 ? key.currency1 : key.currency0;

  out.step = "swap";
  const tokOut = c.received[token] || 0n;
  let quoteBack = c.received[quote] || 0n;
  if (flipTo) {
    out.steps.push({ step: "swap", skipped: "flip: token nggak dijual" });
  } else if (tokOut > 0n) {
    try {
      await waitForBalance(signer.provider, token, owner, tokOut);
      const s = await sellToken({ signer, owner, pool: poolId, key, amount: tokOut, maxLossPct: Number(a.maxloss || 5) });
      out.steps.push({ step: "swap", hash: s.hash, received: s.received, sold: s.sold, left: s.left, note: s.note });
      quoteBack += s.received || 0n;
      if (s.partial || !(s.received>0n)) {
        done({...out,ok:false,sent:true,status:"partial",requiresAttention:true,stage:"swap",leftover:s.intermediate,error:"Verify intermediate proceeds"});
        process.exit(1);
      }
      if (s.left > 0n) out.leftover = { token, pool: poolId, amount: s.left };
    } catch (e) {
      out.steps.push({ step: "swap", failed: String(e.shortMessage || e.message).slice(0, 200) });
      out.leftover = { token, pool: poolId, amount: tokOut };
      out.saleError = String(e.shortMessage || e.message).slice(0, 200);
    }
  } else {
    out.steps.push({ step: "swap", skipped: "nggak ada token keluar (ladder belum pernah kena harga), langsung lanjut" });
  }
  out.quoteBack = quoteBack;
  if (out.leftover) {
    done({...out,ok:false,status:"partial",sent:true,requiresAttention:true,stage:"swap",error:"Incomplete sale"});
    process.exit(1);
  }

  if (flipTo === "ask") {
    out.step = "reopen";
    const pr = signer.provider;
    if (tokOut <= 0n) throw new Error("close nggak balikin token: nggak ada yang bisa di-flip ke ask");
    const bal = await waitForBalance(pr, token, owner, tokOut);
    const use = bal < tokOut ? bal : tokOut;
    if (use <= 0n) throw new Error("saldo token hasil close belum kebaca di RPC");
    const s0 = await slot0(pr, poolId);
    const depC0 = q !== 0;
    const plan = planSame(key, s0.tick, use, depC0, c.positions, !!flipTo);
    out.ranges = plan.slices.map(x => [x.tickLower, x.tickUpper]);
    const total = plan.slices.reduce((s, x) => s + x.amount, 0n);
    for (const t of await approvalTxs(pr, owner, token, POSITION_MANAGER, total)) out.steps.push({ step: "approve", ...(await sendTx(signer, t)) });
    checkTick(c.positions[0].referenceTick,s0.tick);
    checkTick(s0.tick,(await slot0(pr,poolId)).tick);
    const tx = openCalldata(key, plan, depC0, owner, deadline());
    const r = await sendTx(signer, { ...tx, to: POSITION_MANAGER, label: `flip → ask ${plan.slices.length} slices` }, { retries: 3 });
    const minted = mintedIds(r.logs, owner);
    out.steps.push({ step: "reopen", hash: r.hash, positions: minted });
    out.positions = minted;
    if (out.positions.length!==plan.slices.length) throw Error("Incomplete mint");
    out.reopened = total;
  } else if (a.reopen || flipTo === "bid") {
    out.step = "reopen";
    const pr = signer.provider;
    const reserve = quote === ZERO ? 100_000_000_000_000n : 0n;
    let dep = quoteBack - reserve;
    if (dep <= 0n) throw new Error(`close cuma balikin ${quoteBack} (raw) ${quote === ZERO ? "ETH" : "USDG"}: nggak ada yang bisa dibuka ulang`);
    const bal = await waitForBalance(pr, quote, owner, dep + reserve);
    if (bal - reserve < dep) {
      if (bal - reserve <= 0n) throw new Error("RPC belum lihat dana dari close (node ketinggalan); coba Zap manual sebentar lagi");
      dep = bal - reserve;
    }
    const s0 = await slot0(pr, poolId);
    const plan = flipTo === "bid" || a.same        // --same: the widths and the split that were closed
      ? planSame(key, s0.tick, dep, q === 0, c.positions, !!flipTo)
      : planLadder(key, s0.tick, dep, q === 0, shape(ids.length));
    const total = plan.slices.reduce((s, x) => s + x.amount, 0n);
    for (const t of await approvalTxs(pr, owner, quote, POSITION_MANAGER, total)) out.steps.push({ step: "approve", ...(await sendTx(signer, t)) });
    checkTick(c.positions[0].referenceTick,s0.tick);
    checkTick(s0.tick,(await slot0(pr,poolId)).tick);
    const tx = openCalldata(key, plan, q === 0, owner, deadline());
    const r = await sendTx(signer, { ...tx, to: POSITION_MANAGER, label: `re-open ${plan.slices.length} slices` }, { retries: 3 });
    const minted = mintedIds(r.logs, owner);
    out.steps.push({ step: "reopen", hash: r.hash, positions: minted });
    out.positions = minted;
    if (out.positions.length!==plan.slices.length) throw Error("Incomplete mint");
    out.reopened = total;
  }
  out.ok = !out.leftover;
  if (!out.ok) out.error = `closed, tapi token belum kejual: ${out.saleError || "sebagian sisa"}`;
  delete out.step;
  done(out);
} catch (e) { fail(e, { step: out.step, steps: out.steps, quoteBack: out.quoteBack }); }

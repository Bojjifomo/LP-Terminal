// LP and swap executor for Ink (Uniswap v4/v3, Aerodrome/Velodrome Slipstream, KyberSwap) and, with `--chain xlayer`,
// X Layer (Uniswap v4/v3, swaps through Uniswap itself). Reads INK_PRIVATE_KEY or XLAYER_PRIVATE_KEY from env and never prints it. Progress goes to stderr as `@@P {...}`, the result to stdout as JSON.
import { pathToFileURL } from "node:url";
import { executionFailure, broadcast, receipt, limit, checkQuote, checkTick, floorAmount, withdrawal, waitForDelta, minimum } from "../../lp_terminal/executors/evm/safety.mjs";
import * as L from "./lib.mjs";
import * as G from "./gauge.mjs";
import * as U from "./uniswap.mjs";

const { ethers, ZERO, WETH, USDT0, NET, refuse } = L;
const GAS_RESERVE = NET.gasReserve, SPARE = Number(ethers.formatEther(GAS_RESERVE));      // always stays in the wallet for gas
const DUST = 10000000000000n;                         // 0.00001 ETH
const MAX128 = (1n << 128n) - 1n;
const TRANSFER = ethers.id("Transfer(address,address,uint256)");
const DAY = 86400;

const progress = (msg, extra = {}) => process.stderr.write(`@@P ${JSON.stringify({ msg, ...extra })}\n`);
const deadline = () => Math.floor(Date.now() / 1000) + 120;
const erc20 = (t, who) => new ethers.Contract(t, L.ERC20_ABI, who);
const sleep = ms => new Promise(r => setTimeout(r, ms));

export function parseArgs(argv) {
  const out = {};
  for (let i = 0; i < argv.length; i++) {
    if (!argv[i].startsWith("--")) continue;
    const next = argv[i + 1];
    if (next === undefined || next.startsWith("--")) out[argv[i].slice(2)] = true;
    else { out[argv[i].slice(2)] = next; i++; }
  }
  return out;
}

function getSigner(provider) {
  const raw = String(process.env[NET.env + "_PRIVATE_KEY"] || "").trim().replace(/^0x/i, "");
  if (!/^[0-9a-fA-F]{64}$/.test(raw)) throw refuse(`${NET.env}_PRIVATE_KEY belum diisi atau bukan 64 hex di .env.`);
  const wallet = new ethers.Wallet("0x" + raw, provider);
  let nonce = 0;
  wallet.sendTransaction = async request => {
    const next = Math.max(nonce, await provider.getTransactionCount(wallet.address, "pending"));
    // A failed estimate stops here, before signing. The margin covers pools that move between estimate and block.
    const gasLimit = await wallet.estimateGas(request) * 13n / 10n;
    const tx = await broadcast(wallet, { ...request, gasLimit, nonce: next }, ethers.keccak256, NET.id);
    nonce = (tx.nonce ?? next) + 1;
    return tx;
  };
  return wallet;
}

// ------------------------------------------------------------- balances ----
const balanceOf = (token, owner, provider) => token === ZERO ? provider.getBalance(owner) : erc20(token, provider).balanceOf(owner);

export function received(logs, token, owner) {
  const who = ethers.zeroPadValue(owner, 32).toLowerCase();
  let net = 0n;
  for (const l of logs) if (l.address.toLowerCase() === token && l.topics.length === 3 && l.topics[0] === TRANSFER) {
    if (l.topics[2].toLowerCase() === who) net += BigInt(l.data);
    if (l.topics[1].toLowerCase() === who) net -= BigInt(l.data);
  }
  return net;
}

// Native ETH has no Transfer log. Compare the balance around the receipt's own block and add back what the
// transaction itself paid (L2 gas plus the L1 data fee of this OP Stack chain).
export async function nativeReceived(rc, owner, provider, wait = sleep) {
  for (const pause of [0, 500, 1000, 2000, 4000]) {
    if (pause) await wait(pause);
    try {
      const raw = await provider.send("eth_getTransactionReceipt", [rc.hash]);
      const at = n => provider.send("eth_getBalance", [owner, "0x" + n.toString(16)]);
      const [after, before] = await Promise.all([at(BigInt(raw.blockNumber)), at(BigInt(raw.blockNumber) - 1n)]);
      const net = BigInt(after) - BigInt(before) + BigInt(raw.gasUsed) * BigInt(raw.effectiveGasPrice) + BigInt(raw.l1Fee || 0);
      if (net >= 0n) return net;
      if (net > -DUST) return 0n;                        // a claim with no ETH fee, off by a gas rounding
    } catch {}
  }
  throw Error("Unverified native proceeds");
}
const proceeds = (rc, token, owner, provider) => token === ZERO ? nativeReceived(rc, owner, provider) : received(rc.logs, token, owner);

// The wallet must really hold `need` before the first transaction. WETH may be topped up from ETH.
async function ensureFunds(token, symbol, need, owner, provider, dec) {
  const [have, eth] = await Promise.all([balanceOf(token, owner, provider), provider.getBalance(owner)]);
  const fmt = x => Number(ethers.formatUnits(x, dec)).toPrecision(5);
  if (eth < GAS_RESERVE) throw refuse(`Saldo ${NET.native} buat gas kurang. Sisain minimal ${SPARE} ${NET.native} di ${NET.name}.`);
  const usable = token === ZERO ? have - GAS_RESERVE : token === WETH ? have + eth - GAS_RESERVE : have;
  if (usable < need) throw refuse(`Saldo ${symbol} kurang: ada ${fmt(usable > 0n ? usable : 0n)}, butuh ${fmt(need)}.`);
}

async function wrapShortfall(token, need, signer) {
  if (token !== WETH) return null;
  const have = await erc20(WETH, signer).balanceOf(signer.address);
  if (have >= need) return null;
  progress(`Wrap ${Number(ethers.formatEther(need - have)).toFixed(5)} ${NET.native} jadi W${NET.native}…`);
  const tx = await new ethers.Contract(WETH, L.WETH_ABI, signer).deposit({ value: need - have });
  await receipt(tx, NET.id);
  await waitForDelta(() => erc20(WETH, signer).balanceOf(signer.address), have, need - have);
  return tx.hash;
}

// Approvals are exact, never unlimited. A second node may lag behind the receipt, so wait until it is visible.
async function visible(read, need) {
  for (const pause of [0, 400, 800, 1600, 3200]) {
    if (pause) await sleep(pause);
    if (await read() >= need) return;
  }
  throw Error("Approval not visible");
}
async function approve(token, spender, need, signer, label) {
  if (token === ZERO) return;
  const c = erc20(token, signer), read = () => c.allowance(signer.address, spender);
  if (await read() >= need) return;
  progress(`Approve token buat ${label}…`);
  await receipt(await c.approve(spender, need), NET.id);
  await visible(read, need);
}
async function approvePermit2(token, spender, need, signer, label) {
  await approve(token, L.PERMIT2, need, signer, "Permit2");
  const p2 = new ethers.Contract(L.PERMIT2, L.PERMIT2_ABI, signer), soon = Math.floor(Date.now() / 1000) + 600;
  const read = async () => { const [amount, exp] = await p2.allowance(signer.address, token, spender); return Number(exp) > soon ? amount : 0n; };
  if (await read() >= need) return;
  progress(`Izinkan Permit2 buat ${label}…`);
  await receipt(await p2.approve(token, spender, need, soon - 600 + DAY), NET.id);
  await visible(read, need);
}
const approveRouter = (token, need, signer) => approvePermit2(token, NET.uniswap.router, need, signer, "swap Uniswap");
async function approveMint(meta, token, need, signer) {
  if (!meta.isV4) return approve(token, meta.dex.npm, need, signer, meta.dex.name);
  if (token !== ZERO) await approvePermit2(token, L.V4_PM, need, signer, "Uniswap v4");
}

// ------------------------------------------------------------ positions ----
async function readPositions(meta, ids, owner, provider) {
  if (!ids.length || ids.length > 24 || new Set(ids).size !== ids.length || ids.some(x => !/^\d+$/.test(x))) throw refuse("ID posisi tidak valid.");
  return Promise.all(ids.map(async id => {
    if (meta.isV4) {
      const pm = new ethers.Contract(L.V4_PM, L.V4_PM_ABI, provider);
      const [[k, info], liquidity, who] = await Promise.all([pm.getPoolAndPositionInfo(id), pm.getPositionLiquidity(id), pm.ownerOf(id)]);
      if (L.v4PoolId(k) !== meta.pool || who.toLowerCase() !== owner.toLowerCase()) throw refuse(`Posisi #${id} bukan dari pool atau wallet ini.`);
      return { id: BigInt(id), liquidity, ...L.decodeV4Ticks(info) };
    }
    const npm = new ethers.Contract(meta.dex.npm, L.NPM_ABI[meta.dex.slipstream], provider);
    const [p, who] = await Promise.all([npm.positions(id), npm.ownerOf(id)]);
    if (p.token0.toLowerCase() !== meta.token0 || p.token1.toLowerCase() !== meta.token1 || Number(p.tier) !== meta.tier) throw refuse(`Posisi #${id} bukan dari pool atau wallet ini.`);
    const gauge = who.toLowerCase() === owner.toLowerCase() ? null : await G.gaugeHolding(meta, id, who, owner, provider);
    if (!gauge && who.toLowerCase() !== owner.toLowerCase()) throw refuse(`Posisi #${id} bukan dari pool atau wallet ini.`);
    return { id: BigInt(id), gauge, liquidity: p.liquidity, tickLower: Number(p.tickLower), tickUpper: Number(p.tickUpper) };
  }));
}

// One transaction for the whole ladder: every NFT is claimed or closed, or none is.
async function withdraw(meta, positions, claim, signer) {
  const spot = await L.readSlot0(meta.pool, signer.provider);
  progress(`${claim ? "Claim fee" : "Tutup"} ${positions.length} NFT di ${meta.dex.name}…`);
  let tx;
  if (meta.isV4) {
    const acts = [], params = [];
    for (const p of positions) {
      const min = claim || !p.liquidity ? null : withdrawal(p, spot.sqrtPriceX96);
      acts.push(claim ? 0x01 : 0x03);                    // DECREASE_LIQUIDITY by 0 collects the fees; BURN_POSITION closes
      params.push(claim ? L.v4Act.decrease(p.id) : L.v4Act.burn(p.id, min?.amount0Min ?? 0n, min?.amount1Min ?? 0n));
    }
    acts.push(0x11);                                     // TAKE_PAIR
    params.push(L.v4Act.takePair(meta.token0, meta.token1, signer.address));
    tx = await new ethers.Contract(L.V4_PM, L.V4_PM_ABI, signer).modifyLiquidities(L.packV4(acts, params), deadline());
  } else {
    const npm = new ethers.Contract(meta.dex.npm, L.NPM_ABI[meta.dex.slipstream], signer), calls = [], enc = (f, a) => calls.push(npm.interface.encodeFunctionData(f, a));
    for (const p of positions) {
      if (!claim && p.liquidity > 0n) enc("decreaseLiquidity", [{ tokenId: p.id, liquidity: p.liquidity, ...withdrawal(p, spot.sqrtPriceX96), deadline: deadline() }]);
      enc("collect", [{ tokenId: p.id, recipient: signer.address, amount0Max: MAX128, amount1Max: MAX128 }]);
      if (!claim) enc("burn", [p.id]);
    }
    tx = await npm.multicall(calls);
  }
  const rc = await receipt(tx, NET.id);
  return { hash: tx.hash, base: await proceeds(rc, meta.base, signer.address, signer.provider), quote: await proceeds(rc, meta.quote, signer.address, signer.provider) };
}

// One transaction for the whole ladder as well, so a ladder is never half open.
async function mint(meta, ranges, is0, signer) {
  const token = is0 ? meta.token0 : meta.token1, total = ranges.reduce((s, r) => s + BigInt(r.raw), 0n);
  await approveMint(meta, token, total, signer);
  const spot = await L.readSlot0(meta.pool, signer.provider);
  checkTick(meta.tick, spot.tick);
  if (ranges.some(r => is0 ? spot.tick >= r.tickLower : spot.tick < r.tickUpper)) throw Error("Price moved into the range");
  progress(`Buka ${ranges.length} slice di ${meta.dex.name}…`);
  let tx;
  if (meta.isV4) {
    const acts = [], params = [];
    for (const r of ranges) {
      const amt = BigInt(r.raw);
      acts.push(0x02);                                   // MINT_POSITION
      params.push(L.v4Act.mint(meta.key, r.tickLower, r.tickUpper, L.liquidityFor(amt, r.tickLower, r.tickUpper, is0), is0 ? amt : 0n, is0 ? 0n : amt, signer.address));
    }
    acts.push(0x0d);                                     // SETTLE_PAIR
    params.push(L.v4Act.settlePair(meta.token0, meta.token1));
    if (token === ZERO) { acts.push(0x14); params.push(L.v4Act.sweep(ZERO, signer.address)); }   // SWEEP the unused ETH back
    tx = await new ethers.Contract(L.V4_PM, L.V4_PM_ABI, signer).modifyLiquidities(L.packV4(acts, params), deadline(), { value: token === ZERO ? total : 0n });
  } else {
    const npm = new ethers.Contract(meta.dex.npm, L.NPM_ABI[meta.dex.slipstream], signer);
    tx = await npm.multicall(ranges.map(r => {
      const amt = BigInt(r.raw), min = floorAmount(amt);
      return npm.interface.encodeFunctionData("mint", [{ token0: meta.token0, token1: meta.token1, tier: meta.tier, tickLower: r.tickLower, tickUpper: r.tickUpper,
        amount0Desired: is0 ? amt : 0n, amount1Desired: is0 ? 0n : amt, amount0Min: is0 ? min : 0n, amount1Min: is0 ? 0n : min,
        recipient: signer.address, deadline: deadline(), ...(meta.dex.slipstream ? { sqrtPriceX96: 0n } : {}) }]);
    }));
  }
  const rc = await receipt(tx, NET.id), me = ethers.zeroPadValue(signer.address, 32).toLowerCase();
  const ids = rc.logs.filter(l => l.address.toLowerCase() === meta.dex.npm && l.topics.length === 4 && l.topics[0] === TRANSFER &&
    BigInt(l.topics[1]) === 0n && l.topics[2].toLowerCase() === me).map(l => String(BigInt(l.topics[3])));
  return { hash: tx.hash, ids };
}

// ----------------------------------------------------------------- swap ----
const kyber = async (path, init) => {
  const r = await fetch("https://aggregator-api.kyberswap.com/ink/api/v1/" + path, { ...init, headers: { "Content-Type": "application/json", "x-client-id": "lp-terminal" }, signal: AbortSignal.timeout(15000) });
  const j = await r.json();
  if (j.code !== 0 || !j.data) throw Error(`KyberSwap quote: ${j.message || r.status}`);
  return j.data;
};

// Pools of these kinds could always be sold through. KyberSwap also offers others (hooked v4 pools, for one)
// that quote a little better and then refuse the trade, so those are the ones to leave out.
const PLAIN = new Set(["uniswapv3", "uniswap-v4", "aero-cl"]);
const refused = e => e?.code === "CALL_EXCEPTION" && !e.sent && !e.hash;       // the node simulated it and said no: nothing was signed

async function swap(tokenIn, tokenOut, amount, slippage, maxLoss, signer, dry, floor = 0n, pools = "", meta = null) {
  if (NET.uniswap) return uniswap(tokenIn, tokenOut, amount, slippage, maxLoss, signer, dry, floor, pools, meta);
  if (!(amount > 0n)) throw Error("Dust");
  if (tokenIn === tokenOut) throw refuse("Token asal dan tujuan sama.");
  const bps = Number(limit(slippage));
  limit(maxLoss, 50);
  if (!dry) await approve(tokenIn, L.KYBER_ROUTER, amount, signer, "KyberSwap");
  const quote = async (extra = "") => {
    const started = Date.now();
    const q = await kyber(`routes?tokenIn=${L.kyberAddr(tokenIn)}&tokenOut=${L.kyberAddr(tokenOut)}&amountIn=${amount}${extra}`), s = q.routeSummary;
    L.checkRoute(s, q.routerAddress, tokenIn, tokenOut, amount, maxLoss);
    const worst = floorAmount(BigInt(s.amountOut), slippage);
    if (worst < floor) throw Error("Slippage route di bawah batas pool");
    return { started, router: q.routerAddress, s, worst };
  };
  const send = async ({ started, router, s, worst }) => {
    const b = await kyber("route/build", { method: "POST", body: JSON.stringify({ routeSummary: s, sender: signer.address, recipient: signer.address, slippageTolerance: bps, deadline: Math.floor(Date.now() / 1000) + 60 }) });
    // The build step re-prices the route by a few units. Accept 0.1% drift, never below the pool-based floor.
    const least = floorAmount(BigInt(b.amountOut), slippage), drift = worst * 999n / 1000n;
    checkQuote(started, router, b.routerAddress, least, drift > floor ? drift : floor || 1n);
    const value = tokenIn === ZERO ? amount : 0n;
    if (BigInt(b.transactionValue || 0) !== value) throw Error("Unexpected quote value");
    progress("Kirim swap KyberSwap…");
    return { tx: await signer.sendTransaction({ to: L.KYBER_ROUTER, data: b.data, value }), least, s };
  };
  // The best route first. When the chain refuses it, ask again without each unusual kind of pool it used,
  // then with plain pools only, and take the best of those that passes. Every one meets the same limits.
  const others = async s => {
    const odd = [...new Set((s.route || []).flat().map(x => String(x.exchange)))].filter(x => /^[\w.-]+$/.test(x) && !PLAIN.has(x)).slice(0, 4);
    const asks = [...odd.map(x => `&excludedSources=${x}`), ...(odd.length > 1 ? [`&excludedSources=${odd.join(",")}`] : []),
      `&includedSources=${[...PLAIN].join(",")}`, "&onlyDirectPools=true"];
    const found = (await Promise.allSettled(asks.map(quote))).filter(r => r.status === "fulfilled").map(r => r.value);
    const seen = new Set(), key = r => JSON.stringify((r.s.route || []).flat().map(x => x.pool));
    return found.sort((a, b) => BigInt(a.s.amountOut) < BigInt(b.s.amountOut) ? 1 : -1).filter(r => !seen.has(key(r)) && seen.add(key(r)));
  };
  let first = null;
  for (const pause of [0, 1500, 3000]) {
    if (pause) await sleep(pause);
    let sent = null, best;
    try {
      best = await quote();
      if (dry) return { ok: true, dryRun: true, amountOut: best.s.amountOut, amountOutUsd: Number(best.s.amountOutUsd) };
      sent = await send(best);
    } catch (e) {
      if (!refused(e) && !e.unpriced) throw e;
      first ||= e;
      if (refused(e)) {
        progress("Rute ini ditolak, cari rute lain…");
        for (const next of await others(best.s)) {
          try { sent = await send(next); break; } catch (e2) { if (e2.sent || e2.hash) throw e2; }
        }
      }
    }
    if (!sent) continue;
    const { tx, least, s } = sent;
    const rc = await receipt(tx, NET.id), got = await proceeds(rc, tokenOut, signer.address, signer.provider);
    if (got < least) throw Object.assign(Error("Short swap proceeds"), { sent: true, hash: tx.hash });
    return { ok: true, tx: tx.hash, amountOut: got, amountOutUsd: Number(s.amountOutUsd), gasUsd: Number(s.gasUsd) || null };
  }
  throw first.say ? first : refuse("Semua rute swap ditolak waktu dicek. Tunggu sebentar lalu coba lagi.");
}

// X Layer: the same promises as above, without an aggregator. Every price comes from the chain itself.
async function uniswap(tokenIn, tokenOut, amount, slippage, maxLoss, signer, dry, floor, pools, meta) {
  if (!(amount > 0n)) throw Error("Dust");
  if (tokenIn === tokenOut) throw refuse("Token asal dan tujuan sama.");
  limit(slippage); limit(maxLoss, 50);
  const provider = signer?.provider || await L.getProvider(), usdRate = L.STABLES.has(tokenOut) ? 1 : await L.ethUsd(provider);
  const dec = L.STABLES.has(tokenOut) ? 6 : 18, usd = raw => +(Number(raw) / 10 ** dec * usdRate).toFixed(2);
  const check = async () => {
    const started = Date.now(), best = await U.quote(tokenIn, tokenOut, amount, pools, meta, provider);
    if (best.lossPct > maxLoss) throw refuse(`Jual segini rugi ${best.lossPct.toFixed(1)}% dari harga pool, di atas batas ${maxLoss}%. Coba jual sebagian.`);
    const least = floorAmount(best.out, slippage);
    if (least < floor) throw Error("Slippage route di bawah batas pool");
    return { started, best, least };
  };
  if (dry) {
    const { best } = await check();
    const decimals = tokenIn === ZERO ? 18 : Number(await erc20(tokenIn, provider).decimals());
    return { ok: true, dryRun: true, amountIn: String(amount), decimals, amountOut: String(best.out), amountOutUsd: usd(best.out), lossPct: +best.lossPct.toFixed(2), route: best.names };
  }
  if (tokenIn !== ZERO) { await check(); await approveRouter(tokenIn, amount, signer); }       // a bad price stops here, before the first signature
  const router = NET.uniswap.router;
  let last = null;
  for (const pause of [0, 1500, 3000]) {
    if (pause) await sleep(pause);
    const { started, best, least } = await check();
    checkQuote(started, router, router, least, floor || 1n);
    progress(`Kirim swap Uniswap: ${best.names.join(" → ")}…`);
    let tx;
    try { tx = await signer.sendTransaction(U.build(best, tokenIn, tokenOut, amount, least, signer.address, deadline())); }
    catch (e) { if (!refused(e)) throw e; last = e; progress("Harga keburu gerak, quote ulang…"); continue; }
    const rc = await receipt(tx, NET.id), got = await proceeds(rc, tokenOut, signer.address, signer.provider);
    if (got < least) throw Object.assign(Error("Short swap proceeds"), { sent: true, hash: tx.hash });
    return { ok: true, tx: tx.hash, amountOut: got, amountOutUsd: usd(got), gasUsd: null, route: best.names };
  }
  throw last?.say ? last : refuse("Swap ditolak waktu dicek, tiga kali. Token ini mungkin nggak bisa dijual, atau harganya lagi gerak cepet.");
}

// ------------------------------------------------------------ portfolio ----
export async function discoverV4(owner, known, provider) {
  const pm = new ethers.Contract(L.V4_PM, L.V4_PM_ABI, provider), want = Number(await pm.balanceOf(owner)), found = new Set();
  if (!want) return { ids: [], complete: true };
  const mc = new ethers.Contract(L.MULTICALL3, ["function aggregate3((address target, bool allowFailure, bytes callData)[] calls) view returns ((bool success, bytes returnData)[])"], provider);
  const me = ethers.zeroPadValue(owner, 32).toLowerCase();
  const check = async ids => {
    const res = await mc.aggregate3(ids.map(id => ({ target: L.V4_PM, allowFailure: true, callData: pm.interface.encodeFunctionData("ownerOf", [id]) })));
    res.forEach((r, i) => { if (r.success && r.returnData.toLowerCase() === me) found.add(String(ids[i])); });
  };
  const cached = [...new Set(known)].filter(x => /^\d+$/.test(x));
  for (let i = 0; i < cached.length; i += 800) await check(cached.slice(i, i + 800));
  // The v4 NFT is not enumerable. Walk back from the newest id until every NFT the wallet holds is found.
  if (found.size < want) {
    let cursor = Number(await pm.nextTokenId()) - 1;
    const stop = Date.now() + 45000;
    while (cursor > 0 && found.size < want && Date.now() < stop) {
      const jobs = [];
      for (let j = 0; j < 4 && cursor > 0; j++) {
        const lo = Math.max(1, cursor - 799);
        jobs.push(check(Array.from({ length: cursor - lo + 1 }, (_, k) => lo + k)));
        cursor = lo - 1;
      }
      await Promise.all(jobs);
    }
  }
  return { ids: [...found].sort((a, b) => Number(a) - Number(b)), complete: found.size >= want };
}

async function portfolio(owner, provider, known) {
  const eth = await L.ethUsd(provider), warnings = [], items = [], metas = new Map();
  const metaOf = (pool, key) => { if (!metas.has(pool)) metas.set(pool, L.poolMeta(pool, provider, key)); return metas.get(pool); };
  const add = async (label, job) => { try { items.push(await job()); } catch (e) { if (e !== null) warnings.push(`${label}: ${String(e?.say || e?.shortMessage || e?.message).slice(0, 120)}`); } };
  const jobs = [];
  for (const [factory, dex] of Object.entries(L.V3_DEXS)) {
    const npm = new ethers.Contract(dex.npm, L.NPM_ABI[dex.slipstream], provider), fac = new ethers.Contract(factory, L.FACTORY_ABI[dex.slipstream], provider);
    const n = Number(await npm.balanceOf(owner));
    if (n > 200) warnings.push(`${dex.name}: cuma 200 dari ${n} NFT yang dibaca`);
    for (let i = Math.max(0, n - 200); i < n; i++) jobs.push(add(dex.name, async () => {
      const id = await npm.tokenOfOwnerByIndex(owner, i), p = await npm.positions(id);
      if (!p.liquidity && !p.tokensOwed0 && !p.tokensOwed1) throw null;
      const meta = await metaOf((await fac.getPool(p.token0, p.token1, p.tier)).toLowerCase());
      const c = await npm.collect.staticCall({ tokenId: id, recipient: owner, amount0Max: MAX128, amount1Max: MAX128 }, { from: owner });
      return { meta, id, liquidity: p.liquidity, lo: Number(p.tickLower), hi: Number(p.tickUpper), fees: [c.amount0, c.amount1] };
    }));
  }
  const parked = await G.stakedOf(owner, provider).catch(() => { warnings.push("Posisi yang di-stake di gauge belum kebaca, refresh sekali lagi"); return []; });
  for (const { dex, gauge, id, factory } of parked) jobs.push(add(`${dex.name} (stake)`, async () => {
    const p = await new ethers.Contract(dex.npm, L.NPM_ABI[true], provider).positions(id);
    const meta = await metaOf((await new ethers.Contract(factory, L.FACTORY_ABI[true], provider).getPool(p.token0, p.token1, p.tier)).toLowerCase());
    const rewards = await G.pending(meta, gauge, id, owner, provider);
    if (!rewards) warnings.push(`${dex.name} #${id}: reward gauge belum kebaca`);
    return { meta, id, gauge, rewards: rewards || [], liquidity: p.liquidity, lo: Number(p.tickLower), hi: Number(p.tickUpper), fees: [0n, 0n] };
  }));
  const v4 = await discoverV4(owner, known, provider);
  if (!v4.complete) warnings.push("Uniswap v4: belum semua NFT ketemu, refresh sekali lagi");
  const pm = new ethers.Contract(L.V4_PM, L.V4_PM_ABI, provider), sv = new ethers.Contract(L.V4_SV, L.V4_SV_ABI, provider), M256 = (1n << 256n) - 1n;
  for (const id of v4.ids) jobs.push(add("Uniswap v4 #" + id, async () => {
    const [[k, info], liquidity] = await Promise.all([pm.getPoolAndPositionInfo(id), pm.getPositionLiquidity(id)]);
    if (!liquidity) throw null;
    const { tickLower: lo, tickUpper: hi } = L.decodeV4Ticks(info), pool = L.v4PoolId(k);
    const meta = await metaOf(pool, JSON.stringify({ currency0: k.currency0, currency1: k.currency1, fee: Number(k.fee), tickSpacing: Number(k.tickSpacing), hooks: k.hooks }));
    const [p, g] = await Promise.all([sv.getPositionInfo(pool, L.V4_PM, lo, hi, ethers.zeroPadValue(ethers.toBeHex(BigInt(id)), 32)), sv.getFeeGrowthInside(pool, lo, hi)]);
    const owed = (now, last) => (((now - last) & M256) * liquidity) >> 128n;
    return { meta, id: BigInt(id), liquidity, lo, hi, fees: [owed(g[0], p[1]), owed(g[1], p[2])] };
  }));
  await Promise.all(jobs);

  const groups = new Map();
  for (const it of items.sort((a, b) => (a.id < b.id ? -1 : 1))) {
    const k = it.meta.dex.key + ":" + it.meta.pool;
    if (!groups.has(k)) groups.set(k, []);
    groups.get(k).push(it);
  }
  const rows = await Promise.all([...groups.values()].map(async list => {
    const meta = list[0].meta, qUsd = L.quoteUsd(meta, eth);
    const px = t => { const p = 1.0001 ** t * 10 ** (meta.dec0 - meta.dec1); return (meta.quoteIs0 ? 1 / p : p) * qUsd; };
    const usdOf = (a0, a1) => { const b = Number(meta.quoteIs0 ? a1 : a0) / 10 ** meta.baseDec, q = Number(meta.quoteIs0 ? a0 : a1) / 10 ** meta.quoteDec; return b * px(meta.tick) + q * qUsd; };
    let tokenFee = 0, below = 0;
    const positions = list.map(it => {
      const inRange = meta.tick >= it.lo && meta.tick < it.hi;
      if (meta.quoteIs0 ? meta.tick >= it.hi : meta.tick < it.lo) below++;
      tokenFee += Number(meta.quoteIs0 ? it.fees[1] : it.fees[0]) / 10 ** meta.baseDec * px(meta.tick);
      return { tokenId: String(it.id), tickLower: it.lo, tickUpper: it.hi, liquidity: String(it.liquidity), inRange,
        valueUsd: +usdOf(...L.amountsOf(it.liquidity, meta.tick, it.lo, it.hi)).toFixed(4), feesUsd: +usdOf(...it.fees).toFixed(4) };
    });
    const owed = new Map(), staked = list.filter(it => it.gauge).length;
    for (const r of list.flatMap(it => it.rewards || [])) owed.set(r.token, (owed.get(r.token) || 0n) + BigInt(r.raw));
    const rewards = await Promise.all([...owed].map(async ([token, raw]) => {
      const c = erc20(token, provider), [dec, symbol] = await Promise.all([c.decimals(), c.symbol().catch(() => "reward")]);
      return { token, symbol: String(symbol).slice(0, 16), amount: Number(raw) / 10 ** Number(dec) };
    }));
    const sum = f => positions.reduce((s, p) => s + p[f], 0), lo = Math.min(...positions.map(p => p.tickLower)), hi = Math.max(...positions.map(p => p.tickUpper));
    const price = px(meta.tick), [min, max] = [px(lo), px(hi)].sort((a, b) => a - b), inRangeCount = positions.filter(p => p.inRange).length;
    const state = inRangeCount || (meta.tick >= lo && meta.tick < hi) ? "in" : below === positions.length ? "below" : "above";
    const supply = meta.base === ZERO || meta.base === WETH ? 0 : Number(await erc20(meta.base, provider).totalSupply().catch(() => 0n)) / 10 ** meta.baseDec;
    const cap = p => supply > 0 ? +(supply * p).toFixed(2) : null;
    return { id: `${NET.id}-${meta.dex.key}-${positions[0].tokenId}`, dex: meta.dex.key, dexName: meta.dex.name, npm: meta.dex.npm, pool: meta.pool, symbol: meta.baseSymbol, token: meta.base,
      quote: meta.quote, quoteSymbol: meta.quoteSymbol, quoteUsd: qUsd, lpFeePct: meta.fee / 10000, tickSpacing: meta.tickSpacing, hooks: meta.isV4 ? meta.key.hooks : ZERO, v4Key: meta.isV4 ? meta.key : null,
      ...(staked ? { staked, rewards } : {}), positions, posCount: positions.length, inRangeCount, ofPool: 1, nth: 1, kind: positions.length > 1 ? "ladder" : "range", state, tick: meta.tick, tickLower: lo, tickUpper: hi,
      valueUsd: +sum("valueUsd").toFixed(2), feesUsd: +sum("feesUsd").toFixed(2), feesTokenUsd: +tokenFee.toFixed(2), priceUsd: price, rangeMin: min, rangeMax: max,
      rangePct: +((price - min) / (max - min) * 100).toFixed(2), widthPct: +((max - min) / min * 100).toFixed(2),
      edgePct: state === "in" ? +(Math.min(price - min, max - price) / price * 100).toFixed(2) : null, abovePct: state === "above" ? +((price - max) / max * 100).toFixed(2) : null,
      mcapUsd: cap(price), capLo: cap(min), capHi: cap(max) };
  }));
  return { ok: true, chain: NET.id, wallet: owner.toLowerCase(), rows, v4TokenIds: v4.ids, ethUsd: eth, partial: warnings.length > 0, warnings, balances: await balances(owner, provider) };
}

async function balances(owner, provider) {
  const [eth, weth, ...st] = await Promise.all([provider.getBalance(owner), ...[WETH, USDT0, L.USDC, L.USDG].map(t => erc20(t, provider).balanceOf(owner))]);
  const [t, c, g] = st.map(x => Number(x) / 1e6), n = Number(ethers.formatEther(eth)), w = Number(ethers.formatEther(weth));
  return { usdc: t + c + g, hype: n, whype: w, quoteSymbol: "USD stable", nativeSymbol: NET.native, gasReserveHype: SPARE, byQuote: { USDT0: t, USDC: c, USDG: g, [NET.native]: Math.max(0, n - SPARE), ["W" + NET.native]: w + Math.max(0, n - SPARE) } };
}

// -------------------------------------------------------------- actions ----
function finish(meta, minted, ranges, extra) {
  const out = { ok: true, dex: meta.dex.name, pool: meta.pool, positions: minted.ids, newId: minted.ids.length ? `${NET.id}-${meta.dex.key}-${minted.ids[0]}` : undefined, ...extra };
  return minted.ids.length === ranges.length ? out : { ...out, ok: false, requiresAttention: true, status: "partial", error: "Incomplete mint" };
}

export async function run(a) {
  const action = String(a.action || "").toLowerCase(), dry = Boolean(a["dry-run"]), provider = await L.getProvider();
  if (action === "wallet") return { ok: true, address: getSigner(provider).address.toLowerCase() };
  if (action === "balances") return { ok: true, ...(await balances(ethers.getAddress(a.owner), provider)) };
  if (action === "portfolio") return portfolio(ethers.getAddress(a.owner), provider, String(a["v4-ids"] || "").split(","));

  const usd = Number(a.usd), slippage = Number(a.slippage ?? 1), maxLoss = Number(a.maxloss ?? 5);
  if (action === "plan") {
    const meta = await L.poolMeta(a.pool, provider, a.key);
    if (meta.lpHook) throw refuse("Hook pool ini ikut campur waktu LP masuk atau keluar, jadi nggak dibuka dari sini.");
    const plan = L.buildLadder(meta, usd, Number(a.slices), Number(a.top), Number(a.bottom), L.quoteUsd(meta, await L.ethUsd(provider)));
    return { ok: true, pool: meta.pool, dex: meta.dex.name, symbol: meta.baseSymbol, quoteSymbol: meta.quoteSymbol, plan };
  }
  const signer = dry ? null : getSigner(provider), owner = signer ? signer.address : ethers.getAddress(a.owner);
  const simulated = extra => ({ ok: true, dryRun: true, practice: true, ...extra, note: `Simulasi ${action} di ${NET.name} lolos` });

  if (action === "swap" || action === "cleanup") {
    const list = action === "swap" ? [{ token: a.token, raw: a.raw, pct: Number(a.pct ?? 100) }] : JSON.parse(a.tokens || "[]"), sold = [], left = [];
    for (const t of list) {
      const token = String(t.token || "").toLowerCase();
      if (!ethers.isAddress(token)) throw refuse("Alamat token tidak valid.");
      if (action === "cleanup" && L.QUOTES.has(token)) continue;
      const have = await balanceOf(token, owner, provider), free = token === ZERO ? have - GAS_RESERVE : have;
      let amount = t.raw ? BigInt(t.raw) : have * BigInt(Math.round(Math.max(1, Math.min(100, t.pct ?? 100)) * 100)) / 10000n;
      if (token === ZERO && amount > free) amount = free;
      if (amount <= 0n && action === "cleanup") continue;
      if (amount <= 0n || amount > have) throw refuse("Saldo token nggak cukup.");
      let r;
      try { r = await swap(token, L.SELL_TO, amount, slippage, maxLoss, signer, dry, 0n, a.pools); } catch (e) {
        if (action === "swap" || e.sent || e.hash) throw e;
        left.push({ symbol: String(t.symbol || token.slice(0, 8)), e });              // nothing was sold here: the other tokens still can be
        continue;
      }
      if (action === "swap") return dry ? simulated(r) : r;
      sold.push({ token, symbol: t.symbol, ...r });
    }
    if (left.length && !sold.length) throw left[0].e;
    const note = left.length ? { left: left.map(x => x.symbol), note: `Belum kejual: ${left.map(x => x.symbol).join(", ")}. Tokennya masih di wallet.` } : {};
    return { ok: true, dryRun: dry, sold, ...note, noop: !dry && !sold.length, sent: sold.length > 0 && !dry };
  }

  const meta = await L.poolMeta(a.pool, provider, a.key), opens = ["open", "tight-open", "reenter", "flip"].includes(action);
  if (opens && meta.lpHook) throw refuse("Hook pool ini ikut campur waktu LP masuk atau keluar, jadi nggak dibuka dari sini.");

  if (action === "open" || action === "tight-open") {
    const tight = action === "tight-open", qUsd = L.quoteUsd(meta, await L.ethUsd(provider));
    const plan = tight ? L.buildLadder(meta, usd, 1, 0, Math.max(0.1, Number(a.width)), qUsd) : L.buildLadder(meta, usd, Number(a.slices), Number(a.top), Number(a.bottom), qUsd);
    if (dry) return simulated({ dex: meta.dex.name, pool: meta.pool, plan });
    const need = BigInt(plan.totalRaw);
    await ensureFunds(meta.quote, meta.quoteSymbol, need, owner, provider, meta.quoteDec);
    const wrap = await wrapShortfall(meta.quote, need, signer), m = await mint(meta, plan.slices, meta.quoteIs0, signer);
    return finish(meta, m, plan.slices, { txs: [wrap, m.hash].filter(Boolean), plan, depositUsd: usd });
  }

  if (!["close", "claim", "closeswap", "reenter", "flip"].includes(action)) throw refuse(`Aksi '${action}' tidak dikenal di ${NET.name}.`);
  const ids = String(a.ids || "").split(",").map(x => x.trim()).filter(Boolean), olds = await readPositions(meta, ids, owner, provider);
  const to = a.to === "bid" ? "bid" : "ask", is0 = action === "flip" && to === "ask" ? !meta.quoteIs0 : meta.quoteIs0;
  if (dry) return simulated({ dex: meta.dex.name, pool: meta.pool, ids, ...(opens ? { ranges: L.mirrorRanges(olds, meta.tick, meta.tickSpacing, is0, 10n ** 18n) } : {}) });
  if (await provider.getBalance(owner) < GAS_RESERVE) throw refuse(`Saldo ${NET.native} buat gas kurang. Sisain minimal ${SPARE} ${NET.native} di ${NET.name}.`);
  if (opens) {                                           // refuse a ladder that cannot be rebuilt BEFORE closing it
    L.mirrorRanges(olds, meta.tick, meta.tickSpacing, is0, 10n ** 18n);
    if (action === "flip" && !olds.some(p => L.amountsOf(p.liquidity, meta.tick, p.tickLower, p.tickUpper)[is0 ? 0 : 1] >= 1))
      throw refuse(`Posisi ini belum punya ${to === "ask" ? meta.baseSymbol : meta.quoteSymbol} buat di-flip.`);
  }

  const held = await balanceOf(meta.base, owner, provider), heldQ = await balanceOf(meta.quote, owner, provider);
  const outUsd = action === "closeswap" ? L.quoteUsd(meta, L.STABLES.has(meta.quote) ? 1 : await L.ethUsd(provider)) : null;   // before closing: a missing price stops here
  const parked = olds.some(p => p.gauge), gauge = !parked ? { txs: [], rewards: [] } : await (action === "claim" ? G.harvest : G.unstake)(meta, olds, signer, receipt, progress);
  const own = action === "claim" ? olds.filter(p => !p.gauge) : olds;                                 // a staked NFT has no swap fee to collect
  const got = own.length ? await withdraw(meta, own, action === "claim", signer) : { hash: null, base: 0n, quote: 0n }, txs = [...gauge.txs, got.hash].filter(Boolean);
  const eth = L.STABLES.has(meta.quote) ? 1 : await L.ethUsd(provider).catch(() => null);
  const basePx = (() => { const p = 1.0001 ** meta.tick * 10 ** (meta.dec0 - meta.dec1); return meta.quoteIs0 ? 1 / p : p; })();
  const usdOf = (token, raw) => eth ? +(Number(raw) / 10 ** (token === meta.base ? meta.baseDec : meta.quoteDec) * (token === meta.base ? basePx : 1) * eth).toFixed(2) : null;
  const worth = eth ? +(usdOf(meta.base, got.base) + usdOf(meta.quote, got.quote)).toFixed(2) : null;
  const done = { ok: true, dex: meta.dex.name, pool: meta.pool, ids, txs, received: { [meta.base]: String(got.base) }, ...(parked ? { rewards: gauge.rewards } : {}),
    ...(gauge.loose?.length ? { note: `Reward masuk, tapi NFT #${gauge.loose.join(", #")} belum ke-stake lagi. NFT-nya aman di wallet.` } : {}), ...(action === "claim" ? { claimedUsd: worth } : { outUsd: worth }) };
  if (action === "close" || action === "claim") return done;

  const settle = async (token, before, amount) => token === ZERO ? amount : waitForDelta(() => balanceOf(token, owner, provider), before, amount);
  let sale = null;
  // Close + swap ends in the chain's one dollar, whatever the pool is quoted in. A re-entry needs the pool's own quote.
  const target = action === "closeswap" ? L.SELL_TO : meta.quote;
  if (action !== "flip" && got.base > 0n && meta.base !== target) {
    await settle(meta.base, held, got.base);
    const spot = await L.readSlot0(meta.pool, provider);
    checkTick(meta.tick, spot.tick);
    const floor = minimum(got.base, !meta.quoteIs0, spot.sqrtPriceX96, meta.fee / 1e6, maxLoss);
    try {
      sale = await swap(meta.base, target, got.base, slippage, maxLoss, signer, false, target === meta.quote ? floor : L.usdcFloor(floor, meta.quoteDec, outUsd), a.pools, meta);
    } catch (e) {
      if (!e.sent && !e.hash) e.kept = meta.baseSymbol;                               // closed, and certain that the sale was not sent
      throw e;
    }
    txs.push(sale.tx);
  }
  if (action === "closeswap") return { ...done, swap: sale };

  const token = is0 ? meta.token0 : meta.token1, isQuote = token === meta.quote;
  let funds = isQuote ? got.quote + BigInt(sale?.amountOut || 0) : got.base;
  if (funds <= 0n) throw refuse(`Close nggak balikin ${isQuote ? meta.quoteSymbol : meta.baseSymbol} buat dibuka lagi.`);
  funds = await settle(token, isQuote ? heldQ : held, funds);
  if (token === ZERO) { const free = await provider.getBalance(owner) - GAS_RESERVE; if (free < funds) funds = free; }
  const fresh = await L.readSlot0(meta.pool, provider);
  checkTick(meta.tick, fresh.tick);
  const ranges = L.mirrorRanges(olds, fresh.tick, meta.tickSpacing, is0, funds), m = await mint({ ...meta, tick: fresh.tick }, ranges, is0, signer);
  txs.push(m.hash);
  return finish(meta, m, ranges, { ids, txs, swap: sale, ranges, depositUsd: usdOf(token, funds) });
}

if (process.argv[1] && import.meta.url === pathToFileURL(process.argv[1]).href) {
  const a = parseArgs(process.argv.slice(2)), show = o => console.log(JSON.stringify(o, (_, v) => typeof v === "bigint" ? String(v) : v));
  const reads = a["dry-run"] || ["wallet", "balances", "portfolio", "plan"].includes(a.action);
  try {
    const out = await run(a);
    show(out);
    process.exitCode = out.ok ? 0 : 1;
  } catch (e) {
    if (reads) show({ ok: false, sent: false, retryable: true, error: e.say || /429/.test(e.message) && "RPC 429. Tunggu sebentar." || `Baca chain gagal: ${String(e.shortMessage || e.message).slice(0, 140)}` });
    else { const r = executionFailure(e); show(e.say && r.sent === false ? { ...r, error: e.say + " Belum dikirim." } : e.kept ? { ...r, error: `Posisi udah ditutup, tapi ${e.kept} belum kejual dan masih di wallet. ${e.say || ""} Jual lewat Swap.`.replace("  ", " ") } : r); }
    process.exitCode = 1;
  }
  process.exit();
}

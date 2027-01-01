// BNB Smart Chain (56) V3 LP & Swap Executor (PancakeSwap V3 + Uniswap V3 + KyberSwap BSC)
// Reads BNB_PRIVATE_KEY from env (never prints the key). Emits progress via `@@P {...}` on stderr and JSON on stdout.
import {executionFailure,broadcast,receipt,limit,checkQuote,checkTick,floorAmount,withdrawal,waitForDelta,ladderUnits,minimum} from "./safety.mjs";
import { saleSlippage, slippageAbove, nodeTrouble, readTwice } from "./sale.mjs";
import { ethers } from "ethers";

import { CHAIN_ID, RPCS, V4_SV } from "./bnb_rpc.mjs";

const USDT = "0x55d398326f99059ff775485246999027b3197955";
const USDC = "0x8ac76a51cc950d9822d68b83fe1ad97b32cd580d";
const WBNB = "0xbb4cdb9cbd36b01bd1cbaebf2de08d9173bc095c";
const ZERO = "0x0000000000000000000000000000000000000000";
const STABLES = new Set([USDT, USDC]);
const QUOTES = new Set([USDT, USDC, WBNB, ZERO]);

const V4_PM = "0x7a4a5c919ae2541aed11041a1aeee68f1287f95b";
const PERMIT2 = "0x000000000022d473030f116ddee9f6b43ac78ba3";
const MULTICALL3 = "0xcA11bde05977b3631167028862bE2a173976CA11";
const MULTICALL3_ABI = [
  "function aggregate3((address target, bool allowFailure, bytes callData)[] calls) view returns ((bool success, bytes returnData)[] returnData)",
];

const DEXS = {
  pancake: {
    name: "PancakeSwap v3",
    factory: "0x0bfbcf9fa4f9c56b0f40a671ad40e0805a091865",
    npm: "0x46a15b0b27311cedf172ab29e4f4766fbe7f4364",
  },
  uni: {
    name: "Uniswap v3",
    factory: "0xdb1d10011ad0ff90774d0c6bb92e5c5c8b4461f7",
    npm: "0x7b8a01b39d58278b5de7e48c8449c9f4f5170613",
  },
  univ4: {
    name: "Uniswap v4",
    npm: V4_PM,
  },
};

const POOL_ABI = [
  "function factory() view returns (address)",
  "function token0() view returns (address)",
  "function token1() view returns (address)",
  "function fee() view returns (uint24)",
  "function tickSpacing() view returns (int24)",
  "function slot0() view returns (uint160 sqrtPriceX96, int24 tick, uint16 observationIndex, uint16 observationCardinality, uint16 observationCardinalityNext, uint32 feeProtocol, bool unlocked)",
];
const UNI_POOL_SLOT0_ABI = [
  "function slot0() view returns (uint160 sqrtPriceX96, int24 tick, uint16 observationIndex, uint16 observationCardinality, uint16 observationCardinalityNext, uint8 feeProtocol, bool unlocked)",
];
const V4_PM_ABI = [
  "function poolKeys(bytes25) view returns (address currency0, address currency1, uint24 fee, int24 tickSpacing, address hooks)",
  "function modifyLiquidities(bytes unlockData, uint256 deadline) payable",
  "function getPoolAndPositionInfo(uint256 tokenId) view returns ((address currency0, address currency1, uint24 fee, int24 tickSpacing, address hooks) poolKey, uint256 info)",
  "function getPositionLiquidity(uint256 tokenId) view returns (uint128)",
  "function ownerOf(uint256 tokenId) view returns (address)",
  "function balanceOf(address owner) view returns (uint256)",
  "function nextTokenId() view returns (uint256)",
];
const V4_SV_ABI = [
  "function getSlot0(bytes32 poolId) view returns (uint160 sqrtPriceX96, int24 tick, uint24 protocolFee, uint24 lpFee)",
  "function getPositionInfo(bytes32 poolId, address owner, int24 tickLower, int24 tickUpper, bytes32 salt) view returns (uint128 liquidity, uint256 feeGrowthInside0LastX128, uint256 feeGrowthInside1LastX128)",
  "function getFeeGrowthInside(bytes32 poolId, int24 tickLower, int24 tickUpper) view returns (uint256 feeGrowthInside0X128, uint256 feeGrowthInside1X128)",
];
const PERMIT2_ABI = [
  "function allowance(address user, address token, address spender) view returns (uint160 amount, uint48 expiration, uint48 nonce)",
  "function approve(address token, address spender, uint160 amount, uint48 expiration)",
];
const FACTORY_ABI = ["function getPool(address,address,uint24) view returns (address)"];
const ERC20_ABI = [
  "function symbol() view returns (string)",
  "function decimals() view returns (uint8)",
  "function totalSupply() view returns (uint256)",
  "function balanceOf(address) view returns (uint256)",
  "function allowance(address,address) view returns (uint256)",
  "function approve(address,uint256) returns (bool)",
];
const WBNB_ABI = ["function deposit() payable", "function withdraw(uint256)"];
const NPM_ABI = [
  "function balanceOf(address) view returns (uint256)",
  "function tokenOfOwnerByIndex(address,uint256) view returns (uint256)",
  "function positions(uint256) view returns (uint96 nonce, address operator, address token0, address token1, uint24 fee, int24 tickLower, int24 tickUpper, uint128 liquidity, uint256 feeGrowthInside0LastX128, uint256 feeGrowthInside1LastX128, uint128 tokensOwed0, uint128 tokensOwed1)",
  "function mint((address token0, address token1, uint24 fee, int24 tickLower, int24 tickUpper, uint256 amount0Desired, uint256 amount1Desired, uint256 amount0Min, uint256 amount1Min, address recipient, uint256 deadline)) payable returns (uint256 tokenId, uint128 liquidity, uint256 amount0, uint256 amount1)",
  "function decreaseLiquidity((uint256 tokenId, uint128 liquidity, uint256 amount0Min, uint256 amount1Min, uint256 deadline)) payable returns (uint256 amount0, uint256 amount1)",
  "function collect((uint256 tokenId, address recipient, uint128 amount0Max, uint128 amount1Max)) payable returns (uint256 amount0, uint256 amount1)",
  "function burn(uint256 tokenId) payable",
];

const ab = ethers.AbiCoder.defaultAbiCoder();
const V4_KEY_TYPE = "tuple(address,address,uint24,int24,address)";
const v4Act = {
  mint: (k, lo, hi, L, max0, max1, owner) => ab.encode([V4_KEY_TYPE, "int24", "int24", "uint256", "uint128", "uint128", "address", "bytes"],
    [[k.currency0, k.currency1, k.fee, k.tickSpacing, k.hooks], lo, hi, L, max0, max1, owner, "0x"]),
  decrease: (id, L, min0 = 0n, min1 = 0n) => ab.encode(["uint256", "uint256", "uint128", "uint128", "bytes"], [id, L, min0, min1, "0x"]),
  burn: (id, min0 = 0n, min1 = 0n) => ab.encode(["uint256", "uint128", "uint128", "bytes"], [id, min0, min1, "0x"]),
  settlePair: (c0, c1) => ab.encode(["address", "address"], [c0, c1]),
  takePair: (c0, c1, to) => ab.encode(["address", "address", "address"], [c0, c1, to]),
  sweep: (c, to) => ab.encode(["address", "address"], [c, to]),
};
const packV4 = (acts, params) => ab.encode(["bytes", "bytes[]"], ["0x" + acts.map(x => x.toString(16).padStart(2, "0")).join(""), params]);

function parseArgs(argv) {
  const out = {};
  for (let i = 0; i < argv.length; i++) {
    const k = argv[i];
    if (k.startsWith("--")) {
      const next = argv[i + 1];
      if (!next || next.startsWith("--")) out[k.slice(2)] = true;
      else { out[k.slice(2)] = next; i++; }
    }
  }
  return out;
}

const progress = (msg, extra = {}) => process.stderr.write(`@@P ${JSON.stringify({ msg, ...extra })}\n`);
const done = (obj) => {
  const expected=obj.ranges?.length ?? obj.plan?.slices?.length;
  if (obj.positions && expected && !obj.dryRun && obj.positions.length!==expected)
    Object.assign(obj,{ok:false,requiresAttention:true,status:"partial",error:"Incomplete mint"});
  console.log(JSON.stringify(obj,(_,v)=>typeof v==="bigint"?String(v):v));
  process.exit(obj.ok===false?1:0);
};
const fail = err => { console.log(JSON.stringify(executionFailure(err))); process.exitCode=1; };

// Made fresh for every transaction: a ladder closes and opens in many of them, and one shared deadline ran out halfway.
const soon = () => Math.floor(Date.now() / 1000) + 120;

async function getProvider() {
  let lastErr;
  for (const url of RPCS) {
    try {
      const p = new ethers.JsonRpcProvider(url, CHAIN_ID, { staticNetwork: true });
      await p.getBlockNumber();
      return p;
    } catch (e) { lastErr = e; }
  }
  throw new Error(`Semua BSC RPC gagal: ${lastErr?.message || lastErr}`);
}

function getSigner(provider) {
  const raw = String(process.env.BNB_PRIVATE_KEY || "").trim().replace(/^0x/i, "");
  if (!/^[0-9a-fA-F]{64}$/.test(raw)) throw new Error("BNB_PRIVATE_KEY belum diisi atau bukan 64 hex di LP-Terminal/.env");
  const wallet=new ethers.Wallet("0x"+raw,provider);
  let nonce=0;
  wallet.sendTransaction=async request=>{
    const next=Math.max(nonce,await provider.getTransactionCount(wallet.address,"pending"));
    const tx=await broadcast(wallet,{...request,nonce:next},ethers.keccak256,"bnb");
    nonce=(tx.nonce ?? next)+1;
    return tx;
  };
  return wallet;
}

async function readSlot0(poolAddr, provider) {
  if (/^0x[0-9a-fA-F]{64}$/.test(String(poolAddr || ""))) {
    const sv = new ethers.Contract(V4_SV, V4_SV_ABI, provider);
    const s = await sv.getSlot0(poolAddr);
    return { sqrtPriceX96: s.sqrtPriceX96, tick: Number(s.tick), lpFee: Number(s.lpFee) };
  }
  try {
    const c = new ethers.Contract(poolAddr, POOL_ABI, provider);
    const s = await c.slot0();
    return { sqrtPriceX96: s.sqrtPriceX96, tick: Number(s.tick) };
  } catch {
    const c = new ethers.Contract(poolAddr, UNI_POOL_SLOT0_ABI, provider);
    const s = await c.slot0();
    return { sqrtPriceX96: s.sqrtPriceX96, tick: Number(s.tick) };
  }
}

async function poolMeta(poolAddr, provider) {
  const pid = String(poolAddr || "").toLowerCase();
  if (/^0x[0-9a-f]{64}$/.test(pid)) {
    const pm = new ethers.Contract(V4_PM, V4_PM_ABI, provider);
    const [k, slot] = await Promise.all([pm.poolKeys(pid.slice(0, 52)), readSlot0(pid, provider)]);
    const t0Low = k.currency0.toLowerCase(), t1Low = k.currency1.toLowerCase();
    const tokMeta = async (addr) => {
      if (addr === ZERO) return ["BNB", 18];
      const c = new ethers.Contract(addr, ERC20_ABI, provider);
      return [await c.symbol().catch(() => "TOK"), Number(await c.decimals().catch(() => 18))];
    };
    const [[sym0, dec0], [sym1, dec1]] = await Promise.all([tokMeta(t0Low), tokMeta(t1Low)]);
    const quoteIs0 = STABLES.has(t0Low) || (!STABLES.has(t1Low) && (t0Low === WBNB || t0Low === ZERO));
    const dynFee = Number(k.fee) === 0x800000 ? Number(slot.lpFee || 0) : Number(k.fee);
    return {
      isV4: true,
      v4Key: { currency0: t0Low, currency1: t1Low, fee: Number(k.fee), tickSpacing: Number(k.tickSpacing), hooks: k.hooks.toLowerCase() },
      pool: pid, dex: DEXS.univ4, factory: V4_PM, fee: dynFee, tickSpacing: Number(k.tickSpacing),
      tick: slot.tick, sqrtPriceX96: slot.sqrtPriceX96,
      token0: t0Low, token1: t1Low, sym0, sym1, dec0, dec1,
      quoteIs0,
      quote: quoteIs0 ? t0Low : t1Low,
      base: quoteIs0 ? t1Low : t0Low,
      quoteSymbol: quoteIs0 ? sym0 : sym1,
      baseSymbol: quoteIs0 ? sym1 : sym0,
      quoteDec: quoteIs0 ? dec0 : dec1,
      baseDec: quoteIs0 ? dec1 : dec0,
    };
  }
  const p = new ethers.Contract(poolAddr, POOL_ABI, provider);
  const [factory, token0, token1, fee, tickSpacing, slot] = await Promise.all([
    p.factory(), p.token0(), p.token1(), p.fee(), p.tickSpacing(), readSlot0(poolAddr, provider),
  ]);
  const fLow = factory.toLowerCase();
  const dex = fLow === DEXS.uni.factory ? DEXS.uni : DEXS.pancake;
  const t0c = new ethers.Contract(token0, ERC20_ABI, provider);
  const t1c = new ethers.Contract(token1, ERC20_ABI, provider);
  const [sym0, dec0, sym1, dec1] = await Promise.all([
    t0c.symbol().catch(() => "T0"), t0c.decimals().catch(() => 18),
    t1c.symbol().catch(() => "T1"), t1c.decimals().catch(() => 18),
  ]);
  const t0Low = token0.toLowerCase(), t1Low = token1.toLowerCase();
  const quoteIs0 = STABLES.has(t0Low) || (!STABLES.has(t1Low) && t0Low === WBNB);
  return {
    isV4: false,
    pool: pid,
    dex, factory: fLow, fee: Number(fee), tickSpacing: Number(tickSpacing),
    tick: slot.tick, sqrtPriceX96: slot.sqrtPriceX96,
    token0: t0Low, token1: t1Low, sym0, sym1, dec0: Number(dec0), dec1: Number(dec1),
    quoteIs0,
    quote: quoteIs0 ? t0Low : t1Low,
    base: quoteIs0 ? t1Low : t0Low,
    quoteSymbol: quoteIs0 ? sym0 : sym1,
    baseSymbol: quoteIs0 ? sym1 : sym0,
    quoteDec: quoteIs0 ? Number(dec0) : Number(dec1),
    baseDec: quoteIs0 ? Number(dec1) : Number(dec0),
  };
}

function alignDown(tick, sp) { return Math.floor(tick / sp) * sp; }
function alignUp(tick, sp) { return Math.ceil(tick / sp) * sp; }
function pctToTicks(pct) { return Math.round(Math.log(1 + pct / 100) / Math.log(1.0001)); }

function buildLadderSlices(meta, usd, slices, topPct, bottomPct, bnbUsd) {
  const sp = meta.tickSpacing;
  const n = Math.max(1, Math.min(12, Number(slices || 5)));
  const quoteUsd = STABLES.has(meta.quote) ? 1.0 : (bnbUsd || 600.0);
  const totalQuote = usd / quoteUsd;
  const scale=10**Math.min(6,meta.quoteDec);
  const units=Math.floor(totalQuote*scale);
  if (!Number.isSafeInteger(units)) throw Error("Invalid quote amount");
  const amounts=ladderUnits(BigInt(units),n);
  const absBot = Math.abs(Number(bottomPct || 60));
  const top = Number(topPct || 0);
  const out = [];
  const totalW = (n * (n + 1)) / 2;

  for (let i = 0; i < n; i++) {
    const pHi = top - (i * (top + absBot)) / n;
    const pLo = top - ((i + 1) * (top + absBot)) / n;
    let tickLower, tickUpper;
    if (!meta.quoteIs0) {
      // price = token1/token0 (quote per base): lower price => lower tick
      tickUpper = alignDown(meta.tick + pctToTicks(pHi), sp);
      tickLower = alignDown(meta.tick + pctToTicks(pLo), sp);
      if (tickUpper >= meta.tick) tickUpper = alignDown(meta.tick, sp) - sp;
      if (tickLower >= tickUpper) tickLower = tickUpper - sp;
    } else {
      // price = token0/token1 inverted: lower base price => higher tick
      tickLower = alignUp(meta.tick - pctToTicks(pHi), sp);
      tickUpper = alignUp(meta.tick - pctToTicks(pLo), sp);
      if (tickLower <= meta.tick) tickLower = alignUp(meta.tick, sp) + sp;
      if (tickUpper <= tickLower) tickUpper = tickLower + sp;
    }
    const share = (i + 1) / totalW;
    const qAmt = Number(amounts[i])/scale;
    out.push({
      slice: i + 1, tickLower, tickUpper,
      pctTop: Number(pHi.toFixed(2)), pctBottom: Number(pLo.toFixed(2)),
      nearPct: Math.abs(Number(pHi.toFixed(2))), farPct: Math.abs(Number(pLo.toFixed(2))),
      quoteAmount: qAmt, amount: qAmt,
      usd: Number((usd * share).toFixed(2)),
    });
  }
  const tot = units/scale;
  return { total: tot, totalQuote: tot, quoteUsd, quoteSymbol: meta.quoteSymbol, realEnd: absBot, slices: out };
}

async function fetchBnbUsd() {
  try {
    const r = await fetch("https://api.dexscreener.com/tokens/v1/bsc/" + WBNB);
    const arr = await r.json();
    const p = Array.isArray(arr) ? arr.find((x) => Number(x.priceUsd) > 0) : null;
    if (p) return Number(p.priceUsd);
  } catch {}
  return 600.0;
}

function received(logs,token,owner) {
  const who=ethers.zeroPadValue(owner,32).toLowerCase();
  let net=0n;
  for (const l of logs) if(l.address.toLowerCase()===token.toLowerCase() &&
      l.topics.length===3 && l.topics[0]===ethers.id("Transfer(address,address,uint256)")) {
    if (l.topics[2].toLowerCase()===who) net+=BigInt(l.data);
    if (l.topics[1].toLowerCase()===who) net-=BigInt(l.data);
  }
  return net;
}

async function burnParams(id,meta,provider) {
  const pm=new ethers.Contract(V4_PM,V4_PM_ABI,provider);
  const [,info]=await pm.getPoolAndPositionInfo(id);
  const pos={...decodeV4Ticks(info),liquidity:await pm.getPositionLiquidity(id)};
  const m=withdrawal(pos,(await readSlot0(meta.pool,provider)).sqrtPriceX96);
  return v4Act.burn(id,m.amount0Min,m.amount1Min);
}

async function kyberSwap(tokenIn, tokenOut, amountInRaw, slippagePct, signer, dry, baseline=0n, approved=false) {
  const started=Date.now();
  if (!(amountInRaw>0n)) throw Error("Dust");
  slippagePct=saleSlippage(slippagePct);
  limit(slippagePct);
  const qUrl = `https://aggregator-api.kyberswap.com/bsc/api/v1/routes?tokenIn=${tokenIn}&tokenOut=${tokenOut}&amountIn=${amountInRaw.toString()}`;
  const qr = await fetch(qUrl, { headers: { "x-client-id": "lp-terminal" } });
  const qj = await qr.json();
  if (qj.code !== 0 || !qj.data?.routeSummary) throw new Error(`KyberSwap BSC quote gagal: ${qj.message || "no route"}`);
  const summary = qj.data.routeSummary;
  const router = qj.data.routerAddress;
  if (dry) return { ok: true, dryRun: true, amountOut: summary.amountOut, amountOutUsd: Number(summary.amountOutUsd || 0), router };

  // After a close the sale has a floor (--maxloss). Tighten the slippage to it rather than refuse a quote that pays enough.
  if (baseline>0n) slippagePct=slippageAbove(BigInt(summary.amountOut),baseline,slippagePct);
  const slipBps=Number(limit(slippagePct));
  const worst=floorAmount(BigInt(summary.amountOut),slippagePct);
  if (!ethers.isAddress(router) || router===ZERO || worst<=0n || worst<baseline ||
      String(summary.tokenIn).toLowerCase()!==tokenIn.toLowerCase() ||
      String(summary.tokenOut).toLowerCase()!==tokenOut.toLowerCase() ||
      BigInt(summary.amountIn)!==amountInRaw) throw Error("Unexpected quote");
  const erc = new ethers.Contract(tokenIn, ERC20_ABI, signer);
  const alw = await erc.allowance(signer.address, router);
  if (alw < amountInRaw) {
    progress("Approve token untuk KyberSwap BSC…");
    if (approved) throw Error("Approval not visible");
    const txA=await erc.approve(router,amountInRaw);
    await receipt(txA,"bnb");
    return kyberSwap(tokenIn,tokenOut,amountInRaw,slippagePct,signer,dry,worst,true);
  }
  const br = await fetch("https://aggregator-api.kyberswap.com/bsc/api/v1/route/build", {
    method: "POST",
    headers: { "Content-Type": "application/json", "x-client-id": "lp-terminal" },
    body: JSON.stringify({ routeSummary: summary, sender: signer.address, recipient: signer.address, slippageTolerance: slipBps, deadline:Math.floor(Date.now()/1000)+60 }),
  });
  const bj = await br.json();
  if (bj.code !== 0 || !bj.data?.data) throw new Error(`KyberSwap build gagal: ${bj.message || "bad build"}`);
  progress("Kirim transaksi KyberSwap BSC…");
  checkQuote(started,router,bj.data.routerAddress || router,floorAmount(BigInt(bj.data.amountOut),slippagePct),worst);
  if (BigInt(bj.data.transactionValue || 0)!==0n) throw Error("Unexpected native value");
  const tx=await signer.sendTransaction({to:router,data:bj.data.data,value:0n});
  const rc = await receipt(tx,"bnb");
  const actual=tokenOut===ZERO ? null : received(rc.logs,tokenOut,signer.address);
  if (actual!==null && actual<worst) throw Error("Short swap proceeds");
  return { ok: true, tx: tx.hash, amountOut: actual, amountOutUsd: Number(summary.amountOutUsd || 0) };
}

function v3Amounts(liquidity, tick, tickLower, tickUpper) {
  const L = Number(liquidity);
  if (L <= 0) return [0, 0];
  const sa = Math.pow(1.0001, tickLower / 2);
  const sb = Math.pow(1.0001, tickUpper / 2);
  const sp = Math.pow(1.0001, tick / 2);
  if (tick < tickLower) return [L * (1 / sa - 1 / sb), 0];
  if (tick >= tickUpper) return [0, L * (sb - sa)];
  return [L * (1 / sp - 1 / sb), L * (sp - sa)];
}

function decodeV4Ticks(info) {
  const s24 = (x) => (x & 0x800000n ? x - 0x1000000n : x);
  return {
    tickLower: Number(s24((info >> 8n) & 0xffffffn)),
    tickUpper: Number(s24((info >> 32n) & 0xffffffn)),
  };
}

async function discoverV4TokenIds(owner, knownIds, provider) {
  const pm = new ethers.Contract(V4_PM, V4_PM_ABI, provider);
  const bal = Number(await readTwice(() => pm.balanceOf(owner)));
  if (!bal) return [];
  const mc = new ethers.Contract(MULTICALL3, MULTICALL3_ABI, provider);
  const ownerLow = owner.toLowerCase();
  const found = new Set();

  const checkBatch = async (ids) => {
    if (!ids.length) return;
    const calls = ids.map((id) => ({
      target: V4_PM,
      allowFailure: true,
      callData: pm.interface.encodeFunctionData("ownerOf", [BigInt(id)]),
    }));
    const res = await readTwice(() => mc.aggregate3.staticCall(calls));
    for (let i = 0; i < res.length; i++) {
      if (!res[i]?.success || !res[i].returnData || res[i].returnData === "0x") continue;
      try {
        const [o] = pm.interface.decodeFunctionResult("ownerOf", res[i].returnData);
        if (String(o).toLowerCase() === ownerLow) found.add(String(ids[i]));
      } catch {}
    }
  };

  // 1) Fast path: verify locally cached tokenIds first (0 scan if all accounted for)
  const uniqueKnown = [...new Set((knownIds || []).map((x) => String(x).trim()).filter((x) => /^\d+$/.test(x)))];
  for (let i = 0; i < uniqueKnown.length; i += 400) {
    await checkBatch(uniqueKnown.slice(i, i + 400));
  }

  // 2) If wallet holds more V4 NFTs than cached, scan backward from nextTokenId via Multicall3
  if (found.size < bal) {
    const nextId = Number(await readTwice(() => pm.nextTokenId()));
    const maxScan = 12000; // ~5 days of BSC Uniswap v4 mints (~100/hr)
    const minId = Math.max(1, nextId - maxScan);
    const BATCH = 400;
    const CONCURRENCY = 3;
    let cursor = nextId - 1;
    while (cursor >= minId && found.size < bal) {
      const chunks = [];
      for (let c = 0; c < CONCURRENCY && cursor >= minId; c++) {
        const chunk = [];
        for (let k = 0; k < BATCH && cursor >= minId; k++, cursor--) {
          if (!found.has(String(cursor))) chunk.push(cursor);
        }
        if (chunk.length) chunks.push(chunk);
      }
      await Promise.all(chunks.map(checkBatch));
    }
  }
  return [...found].sort((a, b) => Number(BigInt(a) - BigInt(b)));
}

async function cmdPortfolio(owner, provider, knownV4Ids = []) {
  const bnbUsd = await fetchBnbUsd();
  const [bnbBal, usdtBal, usdcBal, wbnbBal] = await Promise.all([
    provider.getBalance(owner),
    new ethers.Contract(USDT, ERC20_ABI, provider).balanceOf(owner).catch(() => 0n),
    new ethers.Contract(USDC, ERC20_ABI, provider).balanceOf(owner).catch(() => 0n),
    new ethers.Contract(WBNB, ERC20_ABI, provider).balanceOf(owner).catch(() => 0n),
  ]);
  const rawItems = [];
  // A position the node did not answer for is missing, not closed. Say so: the auto rules then wait instead of switching off.
  let partial = false;
  const missed = e => { if (nodeTrouble(e)) partial = true; };
  const metaCache = new Map();
  const getMeta = async (poolAddr) => {
    const k = String(poolAddr).toLowerCase();
    if (!metaCache.has(k)) metaCache.set(k, await readTwice(() => poolMeta(k, provider)));
    return metaCache.get(k);
  };

  // 1) V3 DEXs (PancakeSwap v3, Uniswap v3)
  for (const [dexKey, dex] of Object.entries(DEXS)) {
    if (!dex.factory) continue;
    const npm = new ethers.Contract(dex.npm, NPM_ABI, provider);
    const fac = new ethers.Contract(dex.factory, FACTORY_ABI, provider);
    let count = 0;
    try { count = Number(await readTwice(() => npm.balanceOf(owner))); } catch (e) { missed(e); continue; }
    const ids = [];
    for (let i = Math.max(0, count - 40); i < count; i++) {
      try { ids.push(await readTwice(() => npm.tokenOfOwnerByIndex(owner, i))); } catch (e) { missed(e); }
    }
    for (const tid of ids) {
      try {
        const pos = await readTwice(() => npm.positions(tid));
        if (pos.liquidity === 0n && pos.tokensOwed0 === 0n && pos.tokensOwed1 === 0n) continue;
        const poolAddr = await readTwice(() => fac.getPool(pos.token0, pos.token1, pos.fee));
        if (!poolAddr || poolAddr === ethers.ZeroAddress) continue;
        const meta = await getMeta(poolAddr);
        const [raw0, raw1] = v3Amounts(pos.liquidity, meta.tick, Number(pos.tickLower), Number(pos.tickUpper));
        const a0 = raw0 / 10 ** meta.dec0, a1 = raw1 / 10 ** meta.dec1;
        let f0 = 0, f1 = 0;
        try {
          const col = await readTwice(() => npm.collect.staticCall({
            tokenId: tid, recipient: owner,
            amount0Max: (1n << 128n) - 1n, amount1Max: (1n << 128n) - 1n,
          }, { from: owner }));
          f0 = Number(col.amount0) / 10 ** meta.dec0;
          f1 = Number(col.amount1) / 10 ** meta.dec1;
        } catch (e) { missed(e); }
        const p10 = Math.pow(1.0001, meta.tick) * 10 ** (meta.dec0 - meta.dec1);
        const quoteUsd = STABLES.has(meta.quote) ? 1.0 : bnbUsd;
        const basePriceInQuote = meta.quoteIs0 ? (1 / p10) : p10;
        const valQuote = meta.quoteIs0 ? (a0 + a1 * basePriceInQuote) : (a1 + a0 * basePriceInQuote);
        const feeQuote = meta.quoteIs0 ? (f0 + f1 * basePriceInQuote) : (f1 + f0 * basePriceInQuote);
        const tl = Number(pos.tickLower), tu = Number(pos.tickUpper);
        const inRange = meta.tick >= tl && meta.tick < tu;
        const below = meta.quoteIs0 ? meta.tick >= tu : meta.tick < tl;
        rawItems.push({
          dexKey: dexKey === "pancake" ? "pcs-v3" : "uni-v3",
          dexName: dex.name, npm: dex.npm, meta,
          tokenId: tid.toString(),
          liquidity: pos.liquidity.toString(),
          valueUsd: valQuote * quoteUsd,
          feesUsd: feeQuote * quoteUsd,
          inRange, below, tickLower: tl, tickUpper: tu,
        });
      } catch (e) { missed(e); }
    }
  }

  // 2) Uniswap v4 BSC
  // When the search itself fails, the ids known from before are still read.
  const v4TokenIds = await discoverV4TokenIds(owner, knownV4Ids, provider).catch(e => { missed(e); return knownV4Ids.filter(x => /^\d+$/.test(x)); });
  if (v4TokenIds.length) {
    const pm = new ethers.Contract(V4_PM, V4_PM_ABI, provider);
    const sv = new ethers.Contract(V4_SV, V4_SV_ABI, provider);
    const Q128 = 1n << 128n, Q256 = 1n << 256n;
    for (const tidStr of v4TokenIds) {
      try {
        const tid = BigInt(tidStr);
        const [[k, info], liq] = await readTwice(() => Promise.all([
          pm.getPoolAndPositionInfo(tid),
          pm.getPositionLiquidity(tid),
        ]));
        if (liq === 0n) continue;
        const { tickLower: tl, tickUpper: tu } = decodeV4Ticks(info);
        const poolId = ethers.keccak256(ab.encode(
          ["address", "address", "uint24", "int24", "address"],
          [k.currency0, k.currency1, Number(k.fee), Number(k.tickSpacing), k.hooks]
        )).toLowerCase();
        const meta = await getMeta(poolId);
        const [raw0, raw1] = v3Amounts(liq, meta.tick, tl, tu);
        const a0 = raw0 / 10 ** meta.dec0, a1 = raw1 / 10 ** meta.dec1;
        let f0 = 0, f1 = 0;
        try {
          const salt = ethers.zeroPadValue(ethers.toBeHex(tid), 32);
          const [pInfo, fgIn] = await readTwice(() => Promise.all([
            sv.getPositionInfo(poolId, V4_PM, tl, tu, salt),
            sv.getFeeGrowthInside(poolId, tl, tu),
          ]));
          const d0 = (fgIn.feeGrowthInside0X128 - pInfo.feeGrowthInside0LastX128 + Q256) % Q256;
          const d1 = (fgIn.feeGrowthInside1X128 - pInfo.feeGrowthInside1LastX128 + Q256) % Q256;
          f0 = Number((d0 * liq) / Q128) / 10 ** meta.dec0;
          f1 = Number((d1 * liq) / Q128) / 10 ** meta.dec1;
        } catch (e) { missed(e); }
        const p10 = Math.pow(1.0001, meta.tick) * 10 ** (meta.dec0 - meta.dec1);
        const quoteUsd = STABLES.has(meta.quote) ? 1.0 : bnbUsd;
        const basePriceInQuote = meta.quoteIs0 ? (1 / p10) : p10;
        const valQuote = meta.quoteIs0 ? (a0 + a1 * basePriceInQuote) : (a1 + a0 * basePriceInQuote);
        const feeQuote = meta.quoteIs0 ? (f0 + f1 * basePriceInQuote) : (f1 + f0 * basePriceInQuote);
        const inRange = meta.tick >= tl && meta.tick < tu;
        const below = meta.quoteIs0 ? meta.tick >= tu : meta.tick < tl;
        rawItems.push({
          dexKey: "uni-v4", dexName: "Uniswap v4", npm: V4_PM, meta,
          tokenId: tidStr,
          liquidity: liq.toString(),
          valueUsd: valQuote * quoteUsd,
          feesUsd: feeQuote * quoteUsd,
          inRange, below, tickLower: tl, tickUpper: tu,
        });
      } catch (e) { missed(e); }
    }
  }

  // Fetch base token totalSupply once per unique base token to compute exact mcap & range capLo/capHi
  const supplyCache = new Map();
  const getSupply = async (meta) => {
    if (supplyCache.has(meta.base)) return supplyCache.get(meta.base);
    let sup = 0;
    try {
      const raw = await new ethers.Contract(meta.base, ERC20_ABI, provider).totalSupply();
      sup = Number(raw) / 10 ** meta.baseDec;
    } catch {}
    supplyCache.set(meta.base, sup);
    return sup;
  };

  // Group multi-slice ladders by (dexKey, pool) so 1 ladder = 1 row (matching Elysium/RH/Solana)
  const grouped = new Map();
  for (const it of rawItems) {
    const gk = `${it.dexKey}:${it.meta.pool}`;
    if (!grouped.has(gk)) {
      grouped.set(gk, {
        id: `bnb-${it.dexKey}-${it.tokenId}`,
        dex: it.dexKey, dexName: it.dexName, npm: it.npm,
        pool: it.meta.pool, symbol: it.meta.baseSymbol, token: it.meta.base,
        quoteSymbol: it.meta.quoteSymbol,
        lpFeePct: Number((it.meta.fee / 10000).toFixed(2)),
        positions: [], posCount: 0, inRangeCount: 0, ofPool: 1, nth: 1,
        valueUsd: 0, feesUsd: 0, pnlUsd: 0, depositUsd: 0, pnlPct: 0,
        tick: it.meta.tick, tickLower: it.tickLower, tickUpper: it.tickUpper,
        _belowCount: 0, _meta: it.meta,
      });
    }
    const g = grouped.get(gk);
    g.positions.push({
      tokenId: it.tokenId, tickLower: it.tickLower, tickUpper: it.tickUpper,
      liquidity: it.liquidity,
      valueUsd: Number(it.valueUsd.toFixed(2)), feesUsd: Number(it.feesUsd.toFixed(2)), inRange: it.inRange,
    });
    g.posCount = g.positions.length;
    if (it.inRange) g.inRangeCount += 1;
    if (it.below) g._belowCount += 1;
    g.valueUsd += it.valueUsd;
    g.feesUsd += it.feesUsd;
    g.tickLower = Math.min(g.tickLower, it.tickLower);
    g.tickUpper = Math.max(g.tickUpper, it.tickUpper);
  }

  const rows = [];
  for (const g of grouped.values()) {
    const meta = g._meta;
    const belowAll = g._belowCount === g.posCount;
    delete g._belowCount;
    delete g._meta;
    const quoteUsd = STABLES.has(meta.quote) ? 1.0 : bnbUsd;
    const basePxUsd = (t) => {
      const p10 = Math.pow(1.0001, t) * 10 ** (meta.dec0 - meta.dec1);
      return (meta.quoteIs0 ? (1 / p10) : p10) * quoteUsd;
    };
    const priceUsd = basePxUsd(meta.tick);
    const pA = basePxUsd(g.tickLower), pB = basePxUsd(g.tickUpper);
    const priceLo = Math.min(pA, pB), priceHi = Math.max(pA, pB);
    const rangePct = priceHi > priceLo ? ((priceUsd - priceLo) / (priceHi - priceLo)) * 100 : 50;
    const widthPct = priceLo > 0 ? ((priceHi - priceLo) / priceLo) * 100 : null;
    const sup = await getSupply(meta);
    g.valueUsd = Number(g.valueUsd.toFixed(2));
    g.feesUsd = Number(g.feesUsd.toFixed(2));
    g.depositUsd = g.valueUsd;
    g.state = g.inRangeCount > 0 ? "in" : (belowAll ? "below" : "above");
    g.kind = g.posCount > 1 ? "ladder" : "range";
    g.priceUsd = priceUsd;
    g.rangeMin = priceLo;
    g.rangeMax = priceHi;
    g.rangePct = Number(rangePct.toFixed(2));
    g.widthPct = widthPct != null ? Number(widthPct.toFixed(2)) : null;
    g.edgePct = g.state === "in" && priceUsd > 0
      ? Number((Math.min(Math.abs(priceUsd - priceLo) / priceUsd, Math.abs(priceHi - priceUsd) / priceUsd) * 100).toFixed(2))
      : null;
    g.abovePct = g.state === "above" && priceHi > 0
      ? Number((((priceUsd - priceHi) / priceHi) * 100).toFixed(2))
      : null;
    g.mcapUsd = sup > 0 ? Number((sup * priceUsd).toFixed(2)) : null;
    g.capLo = sup > 0 ? Number((sup * priceLo).toFixed(2)) : null;
    g.capHi = sup > 0 ? Number((sup * priceHi).toFixed(2)) : null;
    rows.push(g);
  }

  const valueUsd = rows.reduce((s, r) => s + r.valueUsd, 0);
  const feesUsd = rows.reduce((s, r) => s + r.feesUsd, 0);
  return {
    ok: true, chain: "bnb", wallet: owner.toLowerCase(), rows, v4TokenIds, partial,
    valueUsd: Number(valueUsd.toFixed(2)), netUsd: Number(valueUsd.toFixed(2)),
    feesUsd: Number(feesUsd.toFixed(2)), pnlUsd: 0, depositUsd: Number(valueUsd.toFixed(2)),
    bnbUsd,
    balances: {
      usdc: Number(ethers.formatUnits(usdtBal, 18)) + Number(ethers.formatUnits(usdcBal, 18)),
      usdt: Number(ethers.formatUnits(usdtBal, 18)),
      hype: Number(ethers.formatEther(bnbBal)),
      whype: Number(ethers.formatEther(wbnbBal)),
      quoteSymbol: "USDT", nativeSymbol: "BNB",
    },
  };
}

async function ensureV4Approval(token, neededRaw, signer) {
  if (token === ZERO) return;
  const erc = new ethers.Contract(token, ERC20_ABI, signer);
  const alw1 = await erc.allowance(signer.address, PERMIT2);
  if (alw1 < neededRaw) {
    progress("Approve token → Permit2 (Uniswap v4 BSC)…");
    const tx1 = await erc.approve(PERMIT2, ethers.MaxUint256);
    await receipt(tx1,"bnb");
  }
  const p2 = new ethers.Contract(PERMIT2, PERMIT2_ABI, signer);
  const [alw2, exp] = await p2.allowance(signer.address, token, V4_PM);
  const nowSec = Math.floor(Date.now() / 1000);
  if (alw2 < neededRaw || Number(exp) < nowSec + 3600) {
    progress("Approve Permit2 → Uniswap v4 PositionManager…");
    const max160 = (1n << 160n) - 1n;
    const max48 = (1n << 48n) - 1n;
    const tx2 = await p2.approve(token, V4_PM, max160, max48);
    await receipt(tx2,"bnb");
  }
}

async function ensureQuoteApproval(meta, neededRaw, signer) {
  if (meta.isV4) return ensureV4Approval(meta.quote, neededRaw, signer);
  const erc = new ethers.Contract(meta.quote, ERC20_ABI, signer);
  let bal = await erc.balanceOf(signer.address);
  if (bal < neededRaw && meta.quote === WBNB) {
    const short = neededRaw - bal;
    progress(`Wrap ${Number(ethers.formatEther(short)).toFixed(4)} BNB → WBNB…`);
    const w = new ethers.Contract(WBNB, WBNB_ABI, signer);
    const tx = await w.deposit({ value: short });
    await receipt(tx,"bnb");
  }
  const alw = await erc.allowance(signer.address, meta.dex.npm);
  if (alw < neededRaw) {
    progress(`Approve ${meta.quoteSymbol} untuk ${meta.dex.name}…`);
    const tx = await erc.approve(meta.dex.npm, ethers.MaxUint256);
    await receipt(tx,"bnb");
  }
}

async function main() {
  const a = parseArgs(process.argv.slice(2));
  const action = String(a.action || "").toLowerCase();
  const dry = Boolean(a["dry-run"]);
  const provider = await getProvider();

  if (action === "wallet") {
    const s = getSigner(provider);
    return done({ ok: true, address: s.address.toLowerCase() });
  }

  if (action === "portfolio") {
    const owner = a.owner || getSigner(provider).address;
    const knownV4Ids = String(a["v4-ids"] || "").split(",").map((x) => x.trim()).filter(Boolean);
    return done(await cmdPortfolio(owner, provider, knownV4Ids));
  }

  if (action === "plan") {
    const meta = await poolMeta(a.pool, provider);
    const bnbUsd = await fetchBnbUsd();
    const plan = buildLadderSlices(meta, Number(a.usd || 100), Number(a.slices || 5), Number(a.top || 0), Number(a.bottom || 60), bnbUsd);
    return done({ ok: true, pool: meta.pool, dex: meta.dex.name, symbol: meta.baseSymbol, quoteSymbol: meta.quoteSymbol, plan });
  }

  const signer = dry ? null : getSigner(provider);
  const owner = signer ? signer.address : a.owner;
  if (!owner || !ethers.isAddress(owner)) throw new Error("--owner diperlukan untuk --dry-run");

  if (action === "open" || action === "tight-open") {
    const meta = await poolMeta(a.pool, provider);
    const bnbUsd = await fetchBnbUsd();
    const usd = Number(a.usd || 100);
    const isTight = action === "tight-open";
    const plan = isTight
      ? buildLadderSlices(meta, usd, 1, 0, Math.max(0.5, Number(a.width || 2)), bnbUsd)
      : buildLadderSlices(meta, usd, Number(a.slices || 5), Number(a.top || 0), Number(a.bottom || 60), bnbUsd);
    if (dry) return done({ ok: true, dryRun: true, practice: true, dex: meta.dex.name, pool: meta.pool, plan, note: `Simulasi ${action} ${meta.baseSymbol} di ${meta.dex.name} lolos` });

    const totalRaw = ethers.parseUnits(plan.totalQuote.toFixed(Math.min(6, meta.quoteDec)), meta.quoteDec);
    await ensureQuoteApproval(meta, totalRaw, signer);
    const minted = [], txs = [];

    if (meta.isV4) {
      progress(`Mint ${plan.slices.length} slice atomic di Uniswap v4 BSC…`);
      const acts = [], params = [];
      for (const sl of plan.slices) {
        const qRaw = ethers.parseUnits(sl.quoteAmount.toFixed(Math.min(6, meta.quoteDec)), meta.quoteDec);
        const sa = Math.pow(1.0001, sl.tickLower / 2), sb = Math.pow(1.0001, sl.tickUpper / 2);
        const Lf = meta.quoteIs0 ? Number(qRaw) / (1 / sa - 1 / sb) : Number(qRaw) / (sb - sa);
        const L = BigInt(Math.max(1, Math.floor(Lf * (1 - 1e-6))));
        acts.push(0x02); // MINT_POSITION
        params.push(v4Act.mint(meta.v4Key, sl.tickLower, sl.tickUpper, L, meta.quoteIs0 ? qRaw : 0n, meta.quoteIs0 ? 0n : qRaw, signer.address));
      }
      acts.push(0x0d); // SETTLE_PAIR
      params.push(v4Act.settlePair(meta.token0, meta.token1));
      if (meta.quote === ZERO) {
        acts.push(0x14); // SWEEP
        params.push(v4Act.sweep(ZERO, signer.address));
      }
      const pm = new ethers.Contract(V4_PM, V4_PM_ABI, signer);
      checkTick(meta.tick,(await readSlot0(meta.pool,provider)).tick);
      const tx = await pm.modifyLiquidities(packV4(acts, params), soon(), { value: meta.quote === ZERO ? totalRaw : 0n });
      const rc = await receipt(tx,"bnb");
      txs.push(tx.hash);
      for (const lg of rc.logs || []) {
        if (lg.address.toLowerCase() === V4_PM && lg.topics?.[0] === ethers.id("Transfer(address,address,uint256)") && lg.topics.length === 4) {
          minted.push(BigInt(lg.topics[3]).toString());
        }
      }
      return done({ ok: true, dex: meta.dex.name, pool: meta.pool, positions: minted, txs, plan });
    }

    const npm = new ethers.Contract(meta.dex.npm, NPM_ABI, signer);
    for (const sl of plan.slices) {
      progress(`Mint slice ${sl.slice}/${plan.slices.length} (${sl.usd} USD) di ${meta.dex.name}…`);
      const qRaw = ethers.parseUnits(sl.quoteAmount.toFixed(Math.min(6, meta.quoteDec)), meta.quoteDec);
      checkTick(meta.tick,(await readSlot0(meta.pool,provider)).tick);
      const tx = await npm.mint({
        token0: meta.token0, token1: meta.token1, fee: meta.fee,
        tickLower: sl.tickLower, tickUpper: sl.tickUpper,
        amount0Desired: meta.quoteIs0 ? qRaw : 0n,
        amount1Desired: meta.quoteIs0 ? 0n : qRaw,
        amount0Min:meta.quoteIs0?floorAmount(qRaw):0n, amount1Min:meta.quoteIs0?0n:floorAmount(qRaw), recipient: signer.address, deadline: soon(),
      });
      const rc = await receipt(tx,"bnb");
      txs.push(tx.hash);
      for (const lg of rc.logs || []) {
        if (lg.address.toLowerCase() === meta.dex.npm && lg.topics?.[0] === ethers.id("Transfer(address,address,uint256)") && lg.topics.length === 4) {
          minted.push(BigInt(lg.topics[3]).toString());
        }
      }
    }
    return done({ ok: true, dex: meta.dex.name, pool: meta.pool, positions: minted, txs, plan });
  }

  if (["close", "claim", "closeswap", "reenter"].includes(action)) {
    const meta = await poolMeta(a.pool, provider);
    const ids = String(a.ids || "").split(",").map((x) => x.trim()).filter(Boolean);
    if (!ids.length) throw new Error("--ids diperlukan");

    // For reenter: capture existing slice widths & weights BEFORE closing so we re-open the exact same ladder shape
    const isReenter = action === "reenter";
    const sp = meta.tickSpacing;
    const depositIs0 = meta.quoteIs0;
    let reenterMakeRanges = null;
    if (isReenter) {
      const olds = [];
      if (meta.isV4) {
        const pmRead = new ethers.Contract(V4_PM, V4_PM_ABI, provider);
        for (const id of ids) {
          const tid = BigInt(id);
          const [[, info], liq] = await Promise.all([pmRead.getPoolAndPositionInfo(tid), pmRead.getPositionLiquidity(tid)]);
          const { tickLower: tl, tickUpper: tu } = decodeV4Ticks(info);
          const w = Math.max(sp, tu - tl);
          const sa = Math.pow(1.0001, tl / 2), sb = Math.pow(1.0001, tu / 2);
          const L = Number(liq);
          const weight = depositIs0 ? L * (1 / sa - 1 / sb) : L * (sb - sa);
          olds.push({ width: w, weight });
        }
      } else {
        const npmRead = new ethers.Contract(meta.dex.npm, NPM_ABI, provider);
        for (const id of ids) {
          const pos = await npmRead.positions(BigInt(id));
          const w = Math.max(sp, Number(pos.tickUpper) - Number(pos.tickLower));
          const sa = Math.pow(1.0001, Number(pos.tickLower) / 2), sb = Math.pow(1.0001, Number(pos.tickUpper) / 2);
          const L = Number(pos.liquidity);
          const weight = depositIs0 ? L * (1 / sa - 1 / sb) : L * (sb - sa);
          olds.push({ width: w, weight });
        }
      }
      olds.sort((x, y) => x.weight - y.weight);
      const totalW = olds.reduce((s,o,i)=>s+(o.weight>0 ? o.weight : i+1),0);
      reenterMakeRanges = (curTick) => {
        let edge = depositIs0 ? alignUp(curTick + 1, sp) : alignDown(curTick, sp);
        if (depositIs0 && edge <= curTick) edge += sp;
        if (!depositIs0 && edge >= curTick) edge -= sp;
        return olds.map((o, i) => {
          const lo = depositIs0 ? edge : edge - o.width;
          const hi = depositIs0 ? edge + o.width : edge;
          edge = depositIs0 ? hi : lo;
          const share = (o.weight > 0 ? o.weight : i + 1) / totalW;
          return { slice: i + 1, tickLower: lo, tickUpper: hi, share };
        });
      };
    }

    if (dry) {
      const extraDry = isReenter ? { ranges: reenterMakeRanges(meta.tick) } : {};
      return done({ ok: true, dryRun: true, practice: true, dex: meta.dex.name, pool: meta.pool, ids, ...extraDry,
        note: `Simulasi ${action} ${ids.length} NFT di ${meta.dex.name} lolos` });
    }

      const txs = [];
    const quoteC = meta.quote === ZERO ? null : new ethers.Contract(meta.quote, ERC20_ABI, provider);
    const readQuoteBal = async () => quoteC ? quoteC.balanceOf(signer.address) : provider.getBalance(signer.address);
    const quoteBefore = isReenter ? await readQuoteBal() : 0n;
    const baseC=new ethers.Contract(meta.base,ERC20_ABI,provider);
    const baseBefore=await baseC.balanceOf(signer.address);
    const collected=[];
    let closedTick=meta.tick;

    if (meta.isV4) {
      const acts = [], params = [];
      for (const id of ids) {
        const tid = BigInt(id);
        if (action === "claim") {
          acts.push(0x01); // DECREASE_LIQUIDITY with 0 liquidity = collect fees
          params.push(v4Act.decrease(tid, 0n, 0n, 0n));
        } else {
          acts.push(0x03); // BURN_POSITION
          params.push(await burnParams(tid,meta,provider));
        }
      }
      acts.push(0x11); // TAKE_PAIR
      params.push(v4Act.takePair(meta.token0, meta.token1, signer.address));
      progress(`${action === "claim" ? "Claim fee" : "Close"} ${ids.length} NFT di Uniswap v4 BSC…`);
      const pm = new ethers.Contract(V4_PM, V4_PM_ABI, signer);
      const tx = await pm.modifyLiquidities(packV4(acts, params), soon());
      collected.push(...(await receipt(tx,"bnb")).logs);
      txs.push(tx.hash);
    } else {
      const npm = new ethers.Contract(meta.dex.npm, NPM_ABI, signer);
      for (const id of ids) {
        const tid = BigInt(id);
        if (action !== "claim") {
          const pos = await npm.positions(tid);
          if (pos.liquidity > 0n) {
            progress(`Remove liquidity NFT #${id}…`);
            const txD = await npm.decreaseLiquidity({ tokenId: tid, liquidity: pos.liquidity, ...withdrawal(pos,(await readSlot0(meta.pool,provider)).sqrtPriceX96), deadline: soon() });
            await receipt(txD,"bnb");
            txs.push(txD.hash);
          }
        }
        progress(`Collect fee/token NFT #${id}…`);
        const txC = await npm.collect({ tokenId: tid, recipient: signer.address, amount0Max: (1n << 128n) - 1n, amount1Max: (1n << 128n) - 1n });
        collected.push(...(await receipt(txC,"bnb")).logs);
        txs.push(txC.hash);
        if (action !== "claim") {
          const burn = await npm.burn(tid); await receipt(burn,"bnb"); txs.push(burn.hash);
        }
      }
    }

    const amount=received(collected,meta.base,signer.address);
    let swapRes=null;
    if ((action==="closeswap" || isReenter) && amount>0n) {
      await waitForDelta(()=>baseC.balanceOf(signer.address),baseBefore,amount);
      // The price now, not the one from before the closes: in a dump that one is gone, and the token has to be sold.
      // What the sale may cost against this price is bounded by --maxloss below.
      const spot=await readSlot0(meta.pool,provider);
      closedTick=spot.tick;
      const min=minimum(amount,!meta.quoteIs0,spot.sqrtPriceX96,Number(meta.fee || 0)/1e6,Number(a.maxloss||5));
      swapRes=await kyberSwap(meta.base,meta.quote,amount,Number(a.slippage||1),signer,false,min);
      txs.push(swapRes.tx);
    }
    let claimedUsd;
    // Recorded by the server: a claimed fee is income, not a loss. Native BNB leaves no transfer log, there the server uses the fee it read.
    if (action === "claim" && meta.quote !== ZERO) {
      try {
        const quoteRaw = received(collected, meta.quote, signer.address);
        const quoteUsd = STABLES.has(meta.quote) ? 1 : await fetchBnbUsd();
        const p10 = Math.pow(1.0001, meta.tick) * 10 ** (meta.dec0 - meta.dec1);
        const usd = (Number(quoteRaw) / 10 ** meta.quoteDec + Number(amount) / 10 ** meta.baseDec * (meta.quoteIs0 ? 1 / p10 : p10)) * quoteUsd;
        if (Number.isFinite(usd)) claimedUsd = Number(usd.toFixed(4));
      } catch { /* the claim itself went through: the server falls back to the fee it showed */ }
    }
    if (!isReenter) return done({ok:true,claimedUsd,dex:meta.dex.name,pool:meta.pool,ids,txs,swap:swapRes,
      received:{[meta.base.toLowerCase()]:String(amount)}});

    // Re-entry step 3: re-open the same quote-only ladder shape at the fresh current tick
    let quoteAfter = quoteBefore;
    for (let i = 0; meta.quote===ZERO && i < 6 && quoteAfter <= quoteBefore; i++) {
      if (i) await new Promise((r) => setTimeout(r, 1500));
      quoteAfter = await readQuoteBal();
    }
    const receivedQuote = meta.quote===ZERO ? quoteAfter-quoteBefore :
      await waitForDelta(readQuoteBal,quoteBefore,received(collected,meta.quote,signer.address)+BigInt(swapRes?.amountOut || 0));
    if (receivedQuote <= 0n) throw new Error(`Re-entry: tidak ada ${meta.quoteSymbol} yang kembali setelah close/swap`);

    await ensureQuoteApproval(meta, receivedQuote, signer);
    const freshSlot = await readSlot0(meta.pool, provider);
    checkTick(closedTick,freshSlot.tick);
    const ranges = reenterMakeRanges(freshSlot.tick);
    const minted = [];
    if (meta.isV4) {
      const acts = [], params = [];
      for (const r of ranges) {
        const amt = receivedQuote * BigInt(Math.floor(r.share*1e12))/1000000000000n;
        if (amt <= 0n) throw Error("Dust mint");
        const sa = Math.pow(1.0001, r.tickLower / 2), sb = Math.pow(1.0001, r.tickUpper / 2);
        const Lf = depositIs0 ? Number(amt) / (1 / sa - 1 / sb) : Number(amt) / (sb - sa);
        const L = BigInt(Math.max(1, Math.floor(Lf * (1 - 1e-6))));
        acts.push(0x02); // MINT_POSITION
        params.push(v4Act.mint(meta.v4Key, r.tickLower, r.tickUpper, L, depositIs0 ? amt : 0n, depositIs0 ? 0n : amt, signer.address));
      }
      acts.push(0x0d); // SETTLE_PAIR
      params.push(v4Act.settlePair(meta.token0, meta.token1));
      if (meta.quote === ZERO) {
        acts.push(0x14); // SWEEP
        params.push(v4Act.sweep(ZERO, signer.address));
      }
      progress(`Re-entry: mint ${ranges.length} slice atomic di Uniswap v4 BSC…`);
      const pm = new ethers.Contract(V4_PM, V4_PM_ABI, signer);
      checkTick(meta.tick,(await readSlot0(meta.pool,provider)).tick);
      const txM = await pm.modifyLiquidities(packV4(acts, params), soon(), { value: meta.quote === ZERO ? receivedQuote : 0n });
      const rc = await receipt(txM,"bnb");
      txs.push(txM.hash);
      for (const lg of rc.logs || []) {
        if (lg.address.toLowerCase() === V4_PM && lg.topics?.[0] === ethers.id("Transfer(address,address,uint256)") && lg.topics.length === 4) {
          minted.push(BigInt(lg.topics[3]).toString());
        }
      }
    } else {
      const npm = new ethers.Contract(meta.dex.npm, NPM_ABI, signer);
      for (const r of ranges) {
        const amt = receivedQuote * BigInt(Math.floor(r.share*1e12))/1000000000000n;
        if (amt <= 0n) throw Error("Dust mint");
        progress(`Re-entry: mint slice ${r.slice}/${ranges.length} di ${meta.dex.name}…`);
        checkTick(meta.tick,(await readSlot0(meta.pool,provider)).tick);
        const txM = await npm.mint({
          token0: meta.token0, token1: meta.token1, fee: meta.fee,
          tickLower: r.tickLower, tickUpper: r.tickUpper,
          amount0Desired: depositIs0 ? amt : 0n,
          amount1Desired: depositIs0 ? 0n : amt,
          amount0Min:depositIs0?floorAmount(amt):0n, amount1Min:depositIs0?0n:floorAmount(amt), recipient: signer.address, deadline: soon(),
        });
        const rc = await receipt(txM,"bnb");
        txs.push(txM.hash);
        for (const lg of rc.logs || []) {
          if (lg.address.toLowerCase() === meta.dex.npm && lg.topics?.[0] === ethers.id("Transfer(address,address,uint256)") && lg.topics.length === 4) {
            minted.push(BigInt(lg.topics[3]).toString());
          }
        }
      }
    }
    const reenteredUsd = Number(ethers.formatUnits(receivedQuote, meta.quoteDec)) * (STABLES.has(meta.quote) ? 1.0 : await fetchBnbUsd());
    return done({ ok: true, dex: meta.dex.name, pool: meta.pool, ids, positions: minted, txs, swap: swapRes, ranges, depositUsd: Number(reenteredUsd.toFixed(2)) });
  }

  if (action === "flip") {
    const meta = await poolMeta(a.pool, provider);
    const ids = String(a.ids || "").split(",").map((x) => x.trim()).filter(Boolean);
    const to = String(a.to || "ask").toLowerCase();
    if (!ids.length) throw new Error("--ids diperlukan");
    if (to !== "ask" && to !== "bid") throw new Error("--to ask atau bid");
    const depositIs0 = to === "ask" ? !meta.quoteIs0 : meta.quoteIs0;
    const depositToken = depositIs0 ? meta.token0 : meta.token1;
    const olds = [];
    if (meta.isV4) {
      const pmRead = new ethers.Contract(V4_PM, V4_PM_ABI, provider);
      for (const id of ids) {
        const tid = BigInt(id);
        const [[, info], liq] = await Promise.all([pmRead.getPoolAndPositionInfo(tid), pmRead.getPositionLiquidity(tid)]);
        const { tickLower: tl, tickUpper: tu } = decodeV4Ticks(info);
        const w = Math.max(meta.tickSpacing, tu - tl);
        const sa = Math.pow(1.0001, tl / 2), sb = Math.pow(1.0001, tu / 2);
        const L = Number(liq);
        const weight = depositIs0 ? L * (1 / sa - 1 / sb) : L * (sb - sa);
        olds.push({ width: w, weight });
      }
    } else {
      const npmRead = new ethers.Contract(meta.dex.npm, NPM_ABI, provider);
      for (const id of ids) {
        const pos = await npmRead.positions(BigInt(id));
        const w = Math.max(meta.tickSpacing, Number(pos.tickUpper) - Number(pos.tickLower));
        const sa = Math.pow(1.0001, Number(pos.tickLower) / 2);
        const sb = Math.pow(1.0001, Number(pos.tickUpper) / 2);
        const L = Number(pos.liquidity);
        const weight = depositIs0 ? L * (1 / sa - 1 / sb) : L * (sb - sa);
        olds.push({ width: w, weight });
      }
    }
    // Mirrored Bid-Ask: smallest slice closest to spot, largest slice furthest away (makin naik/turun makin gede)
    olds.sort((x, y) => x.weight - y.weight);
    const totalW = olds.reduce((s,o,i)=>s+(o.weight>0 ? o.weight : i+1),0);
    const sp = meta.tickSpacing;
    const makeRanges = (curTick) => {
      let edge = depositIs0 ? alignUp(curTick + 1, sp) : alignDown(curTick, sp);
      if (depositIs0 && edge <= curTick) edge += sp;
      if (!depositIs0 && edge >= curTick) edge -= sp;
      return olds.map((o, i) => {
        const lo = depositIs0 ? edge : edge - o.width;
        const hi = depositIs0 ? edge + o.width : edge;
        edge = depositIs0 ? hi : lo;
        const share = (o.weight > 0 ? o.weight : i + 1) / totalW;
        return { slice: i + 1, tickLower: lo, tickUpper: hi, share };
      });
    };
    if (dry) {
      const ranges = makeRanges(meta.tick);
      return done({ ok: true, dryRun: true, practice: true, dex: meta.dex.name, pool: meta.pool, to, ranges,
        note: `Simulasi flip → ${to} (${ranges.length} slice mirrored bid-ask 1:2:...:n) di ${meta.dex.name} lolos` });
    }

      const txs = [];
    const ercDep = depositToken === ZERO ? null : new ethers.Contract(depositToken, ERC20_ABI, signer);
    const readDepBal = async () => ercDep ? ercDep.balanceOf(signer.address) : provider.getBalance(signer.address);
    const balBefore = await readDepBal();
    const collected=[];
    if (meta.isV4) {
      const acts = [], params = [];
      for (const id of ids) {
        acts.push(0x03); // BURN_POSITION
        params.push(await burnParams(BigInt(id),meta,provider));
      }
      acts.push(0x11); // TAKE_PAIR
      params.push(v4Act.takePair(meta.token0, meta.token1, signer.address));
      progress(`Flip: close ${ids.length} NFT di Uniswap v4 BSC (tanpa swap)…`);
      const pm = new ethers.Contract(V4_PM, V4_PM_ABI, signer);
      const txB = await pm.modifyLiquidities(packV4(acts, params), soon());
      collected.push(...(await receipt(txB,"bnb")).logs);
      txs.push(txB.hash);
    } else {
      const npm = new ethers.Contract(meta.dex.npm, NPM_ABI, signer);
      for (const id of ids) {
        const tid = BigInt(id);
        const pos = await npm.positions(tid);
        if (pos.liquidity > 0n) {
          progress(`Flip: remove liquidity NFT #${id}…`);
          const txD = await npm.decreaseLiquidity({ tokenId: tid, liquidity: pos.liquidity, ...withdrawal(pos,(await readSlot0(meta.pool,provider)).sqrtPriceX96), deadline: soon() });
          await receipt(txD,"bnb");
          txs.push(txD.hash);
        }
        progress(`Flip: collect NFT #${id} (tanpa swap)…`);
        const txC = await npm.collect({ tokenId: tid, recipient: signer.address, amount0Max: (1n << 128n) - 1n, amount1Max: (1n << 128n) - 1n });
        collected.push(...(await receipt(txC,"bnb")).logs);
        txs.push(txC.hash);
        const burn = await npm.burn(tid); await receipt(burn,"bnb"); txs.push(burn.hash);
      }
    }
    let balAfter = balBefore;
    for (let i = 0; depositToken===ZERO && i < 6 && balAfter <= balBefore; i++) {
      if (i) await new Promise((r) => setTimeout(r, 1500));
      balAfter = await readDepBal();
    }
    const funded = depositToken===ZERO ? balAfter-balBefore :
      await waitForDelta(readDepBal,balBefore,received(collected,depositToken,signer.address));
    if (funded <= 0n) throw new Error(`Close nggak balikin ${to === "ask" ? meta.baseSymbol : meta.quoteSymbol} untuk di-flip`);
    const freshSlot = await readSlot0(meta.pool, provider);
    checkTick(meta.tick,freshSlot.tick);
    const ranges = makeRanges(freshSlot.tick);
    const minted = [];
    if (meta.isV4) {
      await ensureV4Approval(depositToken, funded, signer);
      const acts = [], params = [];
      for (const r of ranges) {
        const amt = funded * BigInt(Math.floor(r.share*1e12))/1000000000000n;
        if (amt <= 0n) throw Error("Dust mint");
        const sa = Math.pow(1.0001, r.tickLower / 2), sb = Math.pow(1.0001, r.tickUpper / 2);
        const Lf = depositIs0 ? Number(amt) / (1 / sa - 1 / sb) : Number(amt) / (sb - sa);
        const L = BigInt(Math.max(1, Math.floor(Lf * (1 - 1e-6))));
        acts.push(0x02); // MINT_POSITION
        params.push(v4Act.mint(meta.v4Key, r.tickLower, r.tickUpper, L, depositIs0 ? amt : 0n, depositIs0 ? 0n : amt, signer.address));
      }
      acts.push(0x0d); // SETTLE_PAIR
      params.push(v4Act.settlePair(meta.token0, meta.token1));
      if (depositToken === ZERO) {
        acts.push(0x14); // SWEEP
        params.push(v4Act.sweep(ZERO, signer.address));
      }
      progress(`Mint flip → ${to} ${ranges.length} slice atomic di Uniswap v4 BSC…`);
      const pm = new ethers.Contract(V4_PM, V4_PM_ABI, signer);
      checkTick(meta.tick,(await readSlot0(meta.pool,provider)).tick);
      const txM = await pm.modifyLiquidities(packV4(acts, params), soon(), { value: depositToken === ZERO ? funded : 0n });
      const rc = await receipt(txM,"bnb");
      txs.push(txM.hash);
      for (const lg of rc.logs || []) {
        if (lg.address.toLowerCase() === V4_PM && lg.topics?.[0] === ethers.id("Transfer(address,address,uint256)") && lg.topics.length === 4) {
          minted.push(BigInt(lg.topics[3]).toString());
        }
      }
    } else {
      const npm = new ethers.Contract(meta.dex.npm, NPM_ABI, signer);
      const alw = await ercDep.allowance(signer.address, meta.dex.npm);
      if (alw < funded) {
        progress(`Approve ${to === "ask" ? meta.baseSymbol : meta.quoteSymbol} untuk ${meta.dex.name}…`);
        const txA = await ercDep.approve(meta.dex.npm, ethers.MaxUint256);
        await receipt(txA,"bnb");
      }
      for (const r of ranges) {
        const amt = funded * BigInt(Math.floor(r.share*1e12))/1000000000000n;
        if (amt <= 0n) throw Error("Dust mint");
        progress(`Mint flip → ${to} slice ${r.slice}/${ranges.length} di ${meta.dex.name}…`);
        checkTick(meta.tick,(await readSlot0(meta.pool,provider)).tick);
        const txM = await npm.mint({
          token0: meta.token0, token1: meta.token1, fee: meta.fee,
          tickLower: r.tickLower, tickUpper: r.tickUpper,
          amount0Desired: depositIs0 ? amt : 0n,
          amount1Desired: depositIs0 ? 0n : amt,
          amount0Min:depositIs0?floorAmount(amt):0n, amount1Min:depositIs0?0n:floorAmount(amt), recipient: signer.address, deadline: soon(),
        });
        const rc = await receipt(txM,"bnb");
        txs.push(txM.hash);
        for (const lg of rc.logs || []) {
          if (lg.address.toLowerCase() === meta.dex.npm && lg.topics?.[0] === ethers.id("Transfer(address,address,uint256)") && lg.topics.length === 4) {
            minted.push(BigInt(lg.topics[3]).toString());
          }
        }
      }
    }
    return done({ ok: true, dex: meta.dex.name, pool: meta.pool, to, positions: minted, txs, ranges });
  }

  if (action === "swap") {
    const tok = String(a.token || "").toLowerCase();
    if (!ethers.isAddress(tok)) throw new Error("--token tidak valid");
    const bal = await new ethers.Contract(tok, ERC20_ABI, provider).balanceOf(owner);
    if (bal === 0n) throw new Error("Saldo token 0 di wallet BNB");
    const pct = a.amount === "all" ? 100 : Math.max(1, Math.min(100, parseFloat(String(a.amount || "100"))));
    const amt = a.raw?BigInt(a.raw):(bal * BigInt(Math.round(pct * 100))) / 10000n;
    if(amt>bal) throw Error("Insufficient proceeds");
    const res = await kyberSwap(tok, USDT, amt, Number(a.slippage || 1), signer || { address: owner }, dry);
    return done(res);
  }

  if (action === "cleanup") {
    const list = JSON.parse(String(a.tokens || "[]"));
    const minUsd = Number(a.minusd || 1);
    const sold = [];
    for (const t of list) {
      if (Number(t.valueUsd || 0) < minUsd || !ethers.isAddress(t.token)) continue;
      if (QUOTES.has(t.token.toLowerCase())) continue;
      const bal = await new ethers.Contract(t.token, ERC20_ABI, provider).balanceOf(owner);
      if (bal === 0n) continue;
      const res = await kyberSwap(t.token, USDT, bal, Number(a.slippage || 1), signer || { address: owner }, dry);
      sold.push({ token: t.token, symbol: t.symbol, ...res });
    }
    return done({ ok: true, dryRun: dry, sold });
  }

  throw new Error(`aksi BNB '${action}' tidak dikenal`);
}

main().catch(fail);

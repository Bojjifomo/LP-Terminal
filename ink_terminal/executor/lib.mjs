// Ink (57073) and X Layer (196): contracts, pool reads and pure ladder math. No wallet and no signing in this file.
// Every address below was checked on-chain: v4 PositionManager.poolManager(), pool.factory()/nft(), NPM.factory().
import { createRequire } from "node:module";
import { ladderUnits } from "../../lp_terminal/executors/evm/safety.mjs";

// ethers is installed once, next to the shared EVM executors.
export const { ethers } = createRequire(new URL("../../lp_terminal/executors/evm/package.json", import.meta.url))("ethers");

// One executor, two chains. `--chain xlayer` picks the second one; without it this is Ink, as it always was.
// `WETH` is the wrapped native coin of the chain (WOKB on X Layer), `USDC` the dollar that sales end in.
const NETS = {
  ink: { id: "ink", name: "Ink", chainId: 57073, native: "ETH", env: "INK", batch: 40, gasReserve: 300000000000000n,      // 0.0003 ETH
    rpcs: ["https://rpc-gel.inkonchain.com", "https://rpc-qnd.inkonchain.com", "https://ink.drpc.org"],
    weth: "0x4200000000000000000000000000000000000006", usdt0: "0x0200c29006150606b650577bbe7b6248f58470c1",
    usdc: "0x2d270e6886d130d724215a266106e6832161eaed", usdg: "0xe343167631d89b6ffc58b88d6b7fb0228795491d", sellTo: "usdc",
    v4Pm: "0x1b35d13a2e2528f192637f14b05f0dc0e7deb566",
    v3: {
      "0x640887a9ba3a9c53ed27d0f7e8246a4f933f3424": { key: "uni-v3", name: "Uniswap v3", npm: "0xc0836e5b058bbe22ae2266e1ac488a1a0fd8dce8", slipstream: false },
      "0x7660bf2adefc687c22906112ca323d60a00358cf": { key: "aero-v3", name: "Aerodrome Slipstream", npm: "0x4857db576ee0e45f10525ec59527bfd10beec60b", slipstream: true },
      "0x04625b046c69577efc40e6c0bb83cdbafab5a55f": { key: "velo-v3", name: "Velodrome Slipstream", npm: "0x991d5546c4b442b4c5fdc4c8b8b8d131deb24702", slipstream: true },
    },
    nativePools: ["0x63469b9532e95c3a269d3070a31cf9f5c23204e7", "0xbeb76cc0b8368dc0e4968de92ee0386f2135463f4ab0737edd7c88b9c58430c6"],
    dexs: "Uniswap v4/v3, Aerodrome dan Velodrome Slipstream" },
  xlayer: { id: "xlayer", name: "X Layer", chainId: 196, native: "OKB", env: "XLAYER", batch: 10, gasReserve: 2000000000000000n,   // 0.002 OKB; the nodes refuse more than 10 calls at once
    rpcs: ["https://rpc.xlayer.tech", "https://xlayerrpc.okx.com", "https://xlayer.drpc.org"],
    weth: "0xe538905cf8410324e03a5a23c1c177a474d59b2b", usdt0: "0x779ded0c9e1022225f8e0630b35a9b54be713736",
    usdc: "0xb6ceceab302e2e4948951ee7843fc24e92933061", usdg: "0x4ae46a509f6b1d9056937ba4500cb143933d2dc8", sellTo: "usdt0",
    v4Pm: "0xcf1eafc6928dc385a342e7c6491d371d2871458b",
    v3: { "0x4b2ab38dbf28d31d467aa8993f6c2585981d6804": { key: "uni-v3", name: "Uniswap v3", npm: "0x315e413a11ab0df498ef83873012430ca36638ae", slipstream: false } },
    nativePools: ["0x9f73888fb725a3409548bc8d2e42365ac063e148", "0x5d7e3ad08b0c52e460787677b0632cd024df437c"],   // WOKB/USDC and WOKB/USDG, the two deepest
    dexs: "Uniswap v4 dan v3",
    // KyberSwap does not serve X Layer, so sales go through Uniswap's own contracts (uniswap.mjs).
    uniswap: { router: "0xda00ae15d3a71466517129255255db7c0c0956d3", quoterV4: "0x8928074ca1b241d8ec02815881c1af11e8bc5219", quoterV3: "0xd1b797d92d87b688193a2b976efc8d577d204343",
      // the deepest pools between the money tokens: [pool, token0, token1, fee]
      hubs: [["0xe3be6a0137f1b0602fc1a4841686f43b340a5082", "0x779ded0c9e1022225f8e0630b35a9b54be713736", "0xe538905cf8410324e03a5a23c1c177a474d59b2b", 500],
        ["0x9f73888fb725a3409548bc8d2e42365ac063e148", "0xb6ceceab302e2e4948951ee7843fc24e92933061", "0xe538905cf8410324e03a5a23c1c177a474d59b2b", 500],
        ["0x5d7e3ad08b0c52e460787677b0632cd024df437c", "0x4ae46a509f6b1d9056937ba4500cb143933d2dc8", "0xe538905cf8410324e03a5a23c1c177a474d59b2b", 500],
        ["0xeeeb3c1f61dc3070c675c2670a3f2188a060012d", "0x779ded0c9e1022225f8e0630b35a9b54be713736", "0xb6ceceab302e2e4948951ee7843fc24e92933061", 100],
        ["0x0cbe0dbe1400e57f371a38bd3b9bc80f7c3676da", "0x4ae46a509f6b1d9056937ba4500cb143933d2dc8", "0x779ded0c9e1022225f8e0630b35a9b54be713736", 100]] } },
};
const picked = process.argv.indexOf("--chain");
export const NET = NETS[picked < 0 ? "ink" : process.argv[picked + 1]];
if (!NET) throw Error("Unknown chain");
export const CHAIN_ID = NET.chainId;
export const RPCS = [(process.env[NET.env + "_RPC_URL"] || "").trim(), ...NET.rpcs].filter(Boolean);
export const ZERO = "0x0000000000000000000000000000000000000000";
export const WETH = NET.weth, USDT0 = NET.usdt0, USDC = NET.usdc, USDG = NET.usdg, SELL_TO = NET[NET.sellTo];
export const V4_POOL_MANAGER = "0x360e68faccca8ca495c1b759fd9eee466db9fb32";      // same address on both chains, like the state view
export const V4_PM = NET.v4Pm;
export const V4_SV = "0x76fd297e2d437cd7f76d50f01afe6160f86e9990";
export const PERMIT2 = "0x000000000022d473030f116ddee9f6b43ac78ba3";
export const MULTICALL3 = "0xca11bde05977b3631167028862be2a173976ca11";
export const KYBER_ROUTER = "0x6131b5fae19ea4f9d964eac0408e4408b66337b5";
export const KYBER_NATIVE = "0xEeeeeEeeeEeEeeEeEeEeeEEEeeeeEeeeeeeeEEeE";
export const DYNAMIC_FEE = 0x800000;
// v4 hook permission bits that run while liquidity is added or removed (incl. their return deltas).
// Such a hook can charge or block an exit, so nothing new is ever opened there.
export const HOOK_LP_MASK = 0xf03;
export const MAX_TICK = 887272;

// Position managers of the Uniswap v3 family. Slipstream (Aerodrome/Velodrome) keys pools by tick spacing, not by fee.
export const V3_DEXS = NET.v3;
const V4_DEX = { key: "v4", name: "Uniswap v4", npm: V4_PM };

// The higher rank is the quote side of a pool. A pool with neither side here cannot be sized in dollars.
const QUOTE_RANK = { [USDT0]: 5, [USDC]: 4, [USDG]: 3, [WETH]: 2, [ZERO]: 1 };
export const STABLES = new Set([USDT0, USDC, USDG]);
export const QUOTES = new Set(Object.keys(QUOTE_RANK));
const SYMBOLS = { [USDT0]: ["USDT0", 6], [USDC]: ["USDC", 6], [USDG]: ["USDG", 6], [WETH]: ["W" + NET.native, 18], [ZERO]: [NET.native, 18] };

export const ERC20_ABI = ["function symbol() view returns (string)", "function decimals() view returns (uint8)", "function totalSupply() view returns (uint256)",
  "function balanceOf(address) view returns (uint256)", "function allowance(address,address) view returns (uint256)", "function approve(address,uint256) returns (bool)"];
export const WETH_ABI = ["function deposit() payable"];
export const V4_PM_ABI = [
  "function poolKeys(bytes25) view returns (address currency0, address currency1, uint24 fee, int24 tickSpacing, address hooks)",
  "function modifyLiquidities(bytes unlockData, uint256 deadline) payable",
  "function getPoolAndPositionInfo(uint256 tokenId) view returns ((address currency0, address currency1, uint24 fee, int24 tickSpacing, address hooks) poolKey, uint256 info)",
  "function getPositionLiquidity(uint256 tokenId) view returns (uint128)",
  "function ownerOf(uint256 tokenId) view returns (address)", "function balanceOf(address owner) view returns (uint256)", "function nextTokenId() view returns (uint256)"];
export const V4_SV_ABI = [
  "function getSlot0(bytes32 poolId) view returns (uint160 sqrtPriceX96, int24 tick, uint24 protocolFee, uint24 lpFee)",
  "function getPositionInfo(bytes32 poolId, address owner, int24 tickLower, int24 tickUpper, bytes32 salt) view returns (uint128 liquidity, uint256 feeGrowthInside0LastX128, uint256 feeGrowthInside1LastX128)",
  "function getFeeGrowthInside(bytes32 poolId, int24 tickLower, int24 tickUpper) view returns (uint256 feeGrowthInside0X128, uint256 feeGrowthInside1X128)"];
export const PERMIT2_ABI = ["function allowance(address user, address token, address spender) view returns (uint160 amount, uint48 expiration, uint48 nonce)",
  "function approve(address token, address spender, uint160 amount, uint48 expiration)"];
const POOL_ABI = ["function factory() view returns (address)", "function token0() view returns (address)", "function token1() view returns (address)",
  "function fee() view returns (uint24)", "function tickSpacing() view returns (int24)"];
const npmAbi = tier => [
  "function balanceOf(address) view returns (uint256)", "function ownerOf(uint256) view returns (address)", "function tokenOfOwnerByIndex(address,uint256) view returns (uint256)",
  `function positions(uint256) view returns (uint96 nonce, address operator, address token0, address token1, ${tier}, int24 tickLower, int24 tickUpper, uint128 liquidity, uint256 feeGrowthInside0LastX128, uint256 feeGrowthInside1LastX128, uint128 tokensOwed0, uint128 tokensOwed1)`,
  `function mint((address token0, address token1, ${tier}, int24 tickLower, int24 tickUpper, uint256 amount0Desired, uint256 amount1Desired, uint256 amount0Min, uint256 amount1Min, address recipient, uint256 deadline${tier.startsWith("int24") ? ", uint160 sqrtPriceX96" : ""})) payable returns (uint256 tokenId, uint128 liquidity, uint256 amount0, uint256 amount1)`,
  "function decreaseLiquidity((uint256 tokenId, uint128 liquidity, uint256 amount0Min, uint256 amount1Min, uint256 deadline)) payable returns (uint256 amount0, uint256 amount1)",
  "function collect((uint256 tokenId, address recipient, uint128 amount0Max, uint128 amount1Max)) payable returns (uint256 amount0, uint256 amount1)",
  "function burn(uint256 tokenId) payable", "function multicall(bytes[] data) payable returns (bytes[] results)"];
export const NPM_ABI = { true: npmAbi("int24 tier"), false: npmAbi("uint24 tier") };
export const FACTORY_ABI = { true: ["function getPool(address,address,int24) view returns (address)"], false: ["function getPool(address,address,uint24) view returns (address)"] };

// A refusal in plain words. Shown as is, because it is always thrown before anything is signed.
export const refuse = say => Object.assign(Error(say), { say });

const ab = ethers.AbiCoder.defaultAbiCoder();
const KEY = ["address", "address", "uint24", "int24", "address"];
const keyArr = k => [k.currency0, k.currency1, k.fee, k.tickSpacing, k.hooks];
export const v4PoolId = k => ethers.keccak256(ab.encode(KEY, keyArr(k))).toLowerCase();
export const v4Act = {
  mint: (k, lo, hi, L, max0, max1, owner) => ab.encode([`tuple(${KEY.join(",")})`, "int24", "int24", "uint256", "uint128", "uint128", "address", "bytes"],
    [keyArr(k), lo, hi, L, max0, max1, owner, "0x"]),
  decrease: id => ab.encode(["uint256", "uint256", "uint128", "uint128", "bytes"], [id, 0n, 0n, 0n, "0x"]),
  burn: (id, min0, min1) => ab.encode(["uint256", "uint128", "uint128", "bytes"], [id, min0, min1, "0x"]),
  settlePair: (c0, c1) => ab.encode(["address", "address"], [c0, c1]),
  takePair: (c0, c1, to) => ab.encode(["address", "address", "address"], [c0, c1, to]),
  sweep: (c, to) => ab.encode(["address", "address"], [c, to]),
};
export const packV4 = (acts, params) => ab.encode(["bytes", "bytes[]"], ["0x" + acts.map(x => x.toString(16).padStart(2, "0")).join(""), params]);

const READS = new Set(["eth_chainId", "eth_blockNumber", "eth_call", "eth_estimateGas", "eth_getBalance", "eth_getTransactionCount", "eth_getTransactionReceipt",
  "eth_getTransactionByHash", "eth_getBlockByNumber", "eth_getLogs", "eth_getCode", "eth_gasPrice", "eth_maxPriorityFeePerGas", "eth_feeHistory"]);
// The chain itself said no: another node would say the same. Every other error is about the node.
export const chainSaidNo = e => e?.code === 3 || /revert|insufficient funds|gas required exceeds|out of gas|nonce too/i.test(String(e?.message || ""));

// A public node can fail for a moment, and ethers then reports a healthy call as reverted ("missing revert data").
// Reads move on to the next node. A signed transaction goes to one node, once.
export class InkProvider extends ethers.JsonRpcProvider {
  constructor(nodes) {
    super("http://localhost", CHAIN_ID, { staticNetwork: true, batchMaxCount: NET.batch });
    this.nodes = nodes.map(send => ({ send, checked: null }));
  }
  async ask(node, payload) {
    node.checked ||= node.send({ jsonrpc: "2.0", id: 1, method: "eth_chainId", params: [] }).then(([r]) => {
      if (!r?.result || BigInt(r.result) !== BigInt(CHAIN_ID)) throw Error("Wrong network");
    });
    try { await node.checked; } catch (e) { node.checked = null; throw e; }
    return node.send(payload);
  }
  async _send(payload) {
    const list = [payload].flat(), done = new Map();
    if (!list.every(p => READS.has(p.method))) return this.ask(this.nodes[0], payload);
    // X Layer's nodes answer a burst with "over rate limit". That passes within a second, so its reads go round again.
    const turns = NET.batch < 40 ? [...this.nodes, 600, ...this.nodes, 1500, ...this.nodes] : [...this.nodes];
    for (const node of turns) {
      const open = list.filter(p => !done.get(p.id)?.ok);
      if (!open.length) break;
      if (typeof node === "number") { if (!open.some(p => done.has(p.id))) break; await new Promise(r => setTimeout(r, node)); continue; }
      try {
        for (const r of await this.ask(node, open.length === 1 ? open[0] : open)) {
          const ok = r?.error ? chainSaidNo(r.error) : r?.result !== undefined;
          if (ok || r?.error && !done.has(r.id)) done.set(r.id, { ok, r });
        }
      } catch {
        if (this.nodes.length > 1 && this.nodes[0] === node) this.nodes.push(this.nodes.shift());   // dead: ask it last from now on
      }
    }
    return list.map(p => done.get(p.id)?.r || { id: p.id, error: { message: "no node answered" } });
  }
  getRpcError(payload, resp) {
    return READS.has(payload.method) && !chainSaidNo(resp.error) ? refuse(`RPC ${NET.name} lagi gangguan. Coba lagi sebentar.`) : super.getRpcError(payload, resp);
  }
}

const httpNode = url => async payload => {
  const req = new ethers.FetchRequest(url);
  req.timeout = 10000;                                   // ethers waits five minutes by default
  req.setThrottleParams({ maxAttempts: 2 });
  req.setHeader("content-type", "application/json");
  req.body = JSON.stringify(payload);
  const res = await req.send();
  res.assertOk();
  return [res.bodyJson].flat();
};
export async function getProvider(nodes = RPCS.map(httpNode)) {
  const p = new InkProvider(nodes);
  await p.send("eth_chainId", []);
  return p;
}

export async function readSlot0(pool, provider) {
  if (pool.length === 66) {
    const s = await new ethers.Contract(V4_SV, V4_SV_ABI, provider).getSlot0(pool);
    return { sqrtPriceX96: s.sqrtPriceX96, tick: Number(s.tick), lpFee: Number(s.lpFee) };
  }
  // Slipstream returns six words and Uniswap seven. The first two (price, tick) are the same.
  const raw = await provider.call({ to: pool, data: "0x3850c7bd" });
  const [sqrtPriceX96, tick] = ab.decode(["uint160", "int24"], raw);
  return { sqrtPriceX96, tick: Number(tick) };
}

const tokenMeta = async (addr, provider) => {
  if (SYMBOLS[addr]) return SYMBOLS[addr];
  const c = new ethers.Contract(addr, ERC20_ABI, provider);
  // A guessed decimals value would size a real trade wrong: let that read fail loudly.
  const [sym, dec] = await Promise.all([c.symbol().catch(() => "TOKEN"), c.decimals()]);
  return [String(sym).slice(0, 32), Number(dec)];
};

export function quoteSide(token0, token1) {
  const a = QUOTE_RANK[token0] || 0, b = QUOTE_RANK[token1] || 0;
  if (!a && !b) throw refuse(`Pool ini nggak punya sisi USDT0/USDC/USDG/${NET.native}, belum didukung.`);
  return a > b;
}

export const hookFlags = hooks => Number(BigInt(hooks || ZERO) & 0x3fffn);
export const hookTouchesLp = hooks => Boolean(hookFlags(hooks) & HOOK_LP_MASK);

function parseKey(text) {
  try {
    const k = JSON.parse(text);
    return { currency0: k.currency0.toLowerCase(), currency1: k.currency1.toLowerCase(), fee: Number(k.fee), tickSpacing: Number(k.tickSpacing), hooks: k.hooks.toLowerCase() };
  } catch { return null; }
}

export async function poolMeta(poolAddr, provider, keyHint) {
  const pool = String(poolAddr || "").toLowerCase();
  let m;
  if (/^0x[0-9a-f]{64}$/.test(pool)) {
    const [k, slot] = await Promise.all([new ethers.Contract(V4_PM, V4_PM_ABI, provider).poolKeys(pool.slice(0, 52)), readSlot0(pool, provider)]);
    let key = { currency0: k.currency0.toLowerCase(), currency1: k.currency1.toLowerCase(), fee: Number(k.fee), tickSpacing: Number(k.tickSpacing), hooks: k.hooks.toLowerCase() };
    // PositionManager only knows pools that already have an NFT position. For the rest the scanner
    // passes the key from the Initialize event. Either way the key must hash to this pool id.
    if (!key.tickSpacing) key = parseKey(keyHint) || key;
    if (!key.tickSpacing || v4PoolId(key) !== pool) throw refuse("Detail pool v4 ini belum kebaca. Refresh daftar pool dulu.");
    if (slot.sqrtPriceX96 <= 0n) throw refuse("Pool belum punya harga.");
    m = { isV4: true, key, dex: V4_DEX, dynamicFee: key.fee === DYNAMIC_FEE, fee: key.fee === DYNAMIC_FEE ? slot.lpFee : key.fee,
      tickSpacing: key.tickSpacing, lpHook: hookTouchesLp(key.hooks), token0: key.currency0, token1: key.currency1, slot };
  } else {
    if (!/^0x[0-9a-f]{40}$/.test(pool)) throw refuse("Alamat pool tidak valid.");
    const c = new ethers.Contract(pool, POOL_ABI, provider);
    const dex = V3_DEXS[(await c.factory().catch(() => ZERO)).toLowerCase()];
    if (!dex) throw refuse(`DEX pool ini belum didukung di ${NET.name}. Yang jalan: ${NET.dexs}.`);
    const [t0, t1, fee, ts, slot] = await Promise.all([c.token0(), c.token1(), c.fee(), c.tickSpacing(), readSlot0(pool, provider)]);
    m = { isV4: false, dex, dynamicFee: dex.slipstream, fee: Number(fee), tickSpacing: Number(ts), lpHook: false, token0: t0.toLowerCase(), token1: t1.toLowerCase(), slot };
    m.tier = dex.slipstream ? m.tickSpacing : m.fee;
  }
  const quoteIs0 = quoteSide(m.token0, m.token1);
  const [[sym0, dec0], [sym1, dec1]] = await Promise.all([tokenMeta(m.token0, provider), tokenMeta(m.token1, provider)]);
  const side = quoteIs0 ? { quote: m.token0, base: m.token1, quoteSymbol: sym0, baseSymbol: sym1, quoteDec: dec0, baseDec: dec1 }
                        : { quote: m.token1, base: m.token0, quoteSymbol: sym1, baseSymbol: sym0, quoteDec: dec1, baseDec: dec0 };
  return { ...m, pool, tick: m.slot.tick, sqrtPriceX96: m.slot.sqrtPriceX96, dec0, dec1, quoteIs0, ...side };
}

// Price of the native coin from two independent on-chain pools. No made-up fallback: a wrong price would size a real trade wrong.
export function agreedPrice(prices) {
  const ok = prices.filter(p => Number.isFinite(p) && p > 10 && p < 1e6);
  if (ok.length !== prices.length || Math.max(...ok) / Math.min(...ok) > 1.03) throw refuse(`Harga ${NET.native} dari dua pool nggak cocok. Quote ditahan dulu.`);
  return ok.reduce((a, b) => a + b, 0) / ok.length;
}
export async function ethUsd(provider) {
  const ticks = await Promise.all(NET.nativePools.map(p => readSlot0(p, provider)));
  return agreedPrice(ticks.map(s => 1e12 / 1.0001 ** s.tick));      // token0 = a dollar (6), token1 = the wrapped native coin (18)
}
// The pool-based minimum, in quote units, as USDC (6 decimals).
export function usdcFloor(floor, quoteDec, usd) {
  if (!(usd > 0 && usd < 1e6)) throw Error("Invalid quote price");
  return floor * BigInt(Math.round(usd * 1e6)) / 10n ** BigInt(quoteDec);
}
export const quoteUsd = (meta, eth) => STABLES.has(meta.quote) ? 1 : eth;

export function amountsOf(liquidity, tick, lo, hi) {
  const L = Number(liquidity), sa = 1.0001 ** (lo / 2), sb = 1.0001 ** (hi / 2), sp = 1.0001 ** (tick / 2);
  if (L <= 0) return [0, 0];
  if (tick < lo) return [L * (1 / sa - 1 / sb), 0];
  if (tick >= hi) return [0, L * (sb - sa)];
  return [L * (1 / sp - 1 / sb), L * (sp - sa)];
}
export function decodeV4Ticks(info) {
  const s24 = x => Number(BigInt.asIntN(24, x));
  return { tickLower: s24(info >> 8n), tickUpper: s24(info >> 32n) };
}
export function liquidityFor(amount, lo, hi, is0) {
  const sa = 1.0001 ** (lo / 2), sb = 1.0001 ** (hi / 2);
  const L = BigInt(Math.floor((is0 ? Number(amount) / (1 / sa - 1 / sb) : Number(amount) / (sb - sa)) * (1 - 1e-6)));
  if (L <= 0n) throw Error("Dust mint");
  return L;
}

const down = (t, sp) => Math.floor(t / sp) * sp, up = (t, sp) => Math.ceil(t / sp) * sp;
// First tick edge a one-sided deposit may use. Five ticks (0.05%) of air so the next swap does not reject the mint.
export const startEdge = (tick, sp, is0) => is0 ? up(tick + 5, sp) : down(tick - 5, sp);

// Quote-only ladder below spot. `top` and `bottom` are percent BELOW spot (0 / 60), same as Elysium and RH.
export function buildLadder(meta, usd, slices, top, bottom, qUsd) {
  const n = Number(slices), sp = meta.tickSpacing, is0 = meta.quoteIs0;
  if (!Number.isInteger(n) || n < 1 || n > 12) throw refuse("Jumlah slice harus 1 sampai 12.");
  if (!(usd > 0 && usd <= 1e7)) throw refuse("Modal tidak valid.");
  if (!(top >= 0 && bottom > top && bottom <= 98)) throw refuse("Bottom harus lebih dalam dari mulai, maksimal 98%.");
  const scale = Math.min(9, meta.quoteDec), whole = Math.floor(usd / qUsd * 10 ** scale);
  if (!Number.isSafeInteger(whole)) throw Error("Invalid quote amount");
  const total = BigInt(whole) * 10n ** BigInt(meta.quoteDec - scale), amounts = ladderUnits(total, n);
  const dir = is0 ? 1 : -1, first = startEdge(meta.tick, sp, is0), at = pct => meta.tick - dir * Math.log(1 - pct / 100) / Math.log(1.0001);
  const edges = [];
  for (let i = 0; i <= n; i++) {
    const want = at(top + (bottom - top) * i / n);
    let e = is0 ? up(want, sp) : down(want, sp);
    const near = i ? edges[i - 1] + dir * sp : first;
    if (dir * (e - near) < 0) e = near;
    if (Math.abs(e) > MAX_TICK) throw refuse("Range di luar batas tick pool.");
    edges.push(e);
  }
  const below = t => (1 - 1.0001 ** (-dir * (t - meta.tick))) * 100;
  const rows = amounts.map((amount, i) => {
    const [a, b] = [edges[i], edges[i + 1]], q = Number(ethers.formatUnits(amount, meta.quoteDec));
    return { slice: i + 1, tickLower: Math.min(a, b), tickUpper: Math.max(a, b), raw: String(amount), nearPct: +below(a).toFixed(2), farPct: +below(b).toFixed(2),
      amount: q, quoteAmount: q, usd: +(q * qUsd).toFixed(2) };
  });
  const tot = Number(ethers.formatUnits(total, meta.quoteDec));
  return { total: tot, totalQuote: tot, totalRaw: String(total), quoteUsd: qUsd, quoteSymbol: meta.quoteSymbol, tickSpacing: sp, realEnd: rows[n - 1].farPct, slices: rows };
}

// Same widths and weights as the closed ladder, laid out again from the current price. Smallest slice nearest.
export function mirrorRanges(olds, tick, sp, is0, total) {
  const sorted = olds.map(o => ({ width: Math.max(sp, o.tickUpper - o.tickLower), weight: amountsOf(o.liquidity, is0 ? -MAX_TICK : MAX_TICK, o.tickLower, o.tickUpper)[is0 ? 0 : 1] }))
    .sort((a, b) => a.weight - b.weight);
  const sum = sorted.reduce((s, o) => s + o.weight, 0);
  if (!(sum > 0)) throw refuse("Posisi lama nggak punya likuiditas.");
  let edge = startEdge(tick, sp, is0), used = 0n;
  return sorted.map((o, i) => {
    const far = edge + (is0 ? o.width : -o.width);
    if (Math.abs(far) > MAX_TICK) throw refuse("Range di luar batas tick pool.");
    const amount = i === sorted.length - 1 ? total - used : total * BigInt(Math.floor(o.weight / sum * 1e12)) / 1000000000000n;
    if (amount <= 0n) throw Error("Dust mint");
    used += amount;
    const r = { slice: i + 1, tickLower: Math.min(edge, far), tickUpper: Math.max(edge, far), raw: String(amount) };
    edge = far;
    return r;
  });
}

export const kyberAddr = t => t === ZERO ? KYBER_NATIVE : t;
export function checkRoute(summary, router, tokenIn, tokenOut, amount, maxLossPct) {
  if (String(router).toLowerCase() !== KYBER_ROUTER || String(summary.tokenIn).toLowerCase() !== kyberAddr(tokenIn).toLowerCase() ||
      String(summary.tokenOut).toLowerCase() !== kyberAddr(tokenOut).toLowerCase() || BigInt(summary.amountIn) !== amount) throw Error("Unexpected quote");
  const a = Number(summary.amountInUsd), b = Number(summary.amountOutUsd);
  if (!(a > 0 && b > 0)) throw Object.assign(refuse("Quote tanpa harga pasar, jadi batas rugi nggak bisa dicek."), { unpriced: true });
  if (b < a * (1 - maxLossPct / 100)) throw refuse(`Route rugi ${((1 - b / a) * 100).toFixed(1)}% dari harga pasar, di atas batas ${maxLossPct}%.`);
}

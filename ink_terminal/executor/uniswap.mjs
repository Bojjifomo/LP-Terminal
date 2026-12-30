// Swaps through Uniswap's own contracts, for a chain no aggregator serves (X Layer).
// Finds up to three hops over the token's own pools and a few deep, fixed ones, asks the official quoters, takes the best.
// No wallet and no signing in this file.
import * as L from "./lib.mjs";

const { ethers, ZERO, WETH, NET, refuse } = L;
const ab = ethers.AbiCoder.defaultAbiCoder();
const THIS = "0x0000000000000000000000000000000000000002", ALL = 1n << 255n;        // the router's words for "me" and "all I hold"
const KEY = "(address currency0, address currency1, uint24 fee, int24 tickSpacing, address hooks)";
const Q4 = new ethers.Interface([`function quoteExactInputSingle((${KEY} poolKey, bool zeroForOne, uint128 exactAmount, bytes hookData)) returns (uint256 amountOut, uint256 gasEstimate)`]);
const Q3 = new ethers.Interface(["function quoteExactInputSingle((address tokenIn, address tokenOut, uint256 amountIn, uint24 fee, uint160 sqrtPriceLimitX96)) returns (uint256 amountOut, uint160 sqrtPriceX96After, uint32 initializedTicksCrossed, uint256 gasEstimate)"]);
const ROUTER = new ethers.Interface(["function execute(bytes commands, bytes[] inputs, uint256 deadline) payable"]);
const money = t => t === ZERO ? WETH : t;                                            // OKB and WOKB are one thing to a route: the router wraps in between
const short = t => ({ [ZERO]: NET.native, [WETH]: "W" + NET.native, [L.USDT0]: "USDT0", [L.USDC]: "USDC", [L.USDG]: "USDG" })[t] || t.slice(0, 8);

// { pool, key } from the scanner, checked against the chain: a v4 key must hash to its id, a v3 pool must come from the factory.
async function verified(list, provider) {
  const [factory, dex] = Object.entries(L.V3_DEXS)[0], fac = new ethers.Contract(factory, L.FACTORY_ABI[dex.slipstream], provider);
  const out = await Promise.all(list.map(async ({ pool, key }) => {
    try {
      const id = String(pool).toLowerCase(), k = { currency0: key.currency0.toLowerCase(), currency1: key.currency1.toLowerCase(), fee: Number(key.fee), tickSpacing: Number(key.tickSpacing), hooks: String(key.hooks || ZERO).toLowerCase() };
      const real = id.length === 66 ? L.v4PoolId(k) : (await fac.getPool(k.currency0, k.currency1, k.fee)).toLowerCase();
      return real === id ? { pool: id, ...k } : null;
    } catch { return null; }
  }));
  return out.filter(Boolean);
}

export function paths(pools, from, to, hops = 3) {
  const out = [], walk = (at, seen, path) => {
    if (at === to && path.length) return out.push(path);
    if (path.length === hops) return;
    for (const p of pools) {
      const [a, b] = [money(p.currency0), money(p.currency1)], next = a === at ? b : b === at ? a : null;
      if (next && !seen.includes(next)) walk(next, [...seen, next], [...path, { ...p, zeroForOne: a === at }]);
    }
  };
  walk(from, [from], []);
  return out;
}

export async function quote(tokenIn, tokenOut, amount, poolsJson, meta, provider) {
  let given = [];
  try { given = JSON.parse(poolsJson || "[]"); } catch {}
  given = given.filter(x => [x?.key?.currency0, x?.key?.currency1].some(t => String(t).toLowerCase() === tokenIn));
  if (meta) given.unshift({ pool: meta.pool, key: meta.key || { currency0: meta.token0, currency1: meta.token1, fee: meta.fee, tickSpacing: meta.tickSpacing, hooks: ZERO } });
  const own = await verified([...new Map(given.slice(0, 9).map(x => [String(x.pool).toLowerCase(), x])).values()], provider);
  const hubs = NET.uniswap.hubs.map(([pool, currency0, currency1, fee]) => ({ pool, currency0, currency1, fee, hooks: ZERO }));
  const all = [...own, ...hubs.filter(h => !own.some(o => o.pool === h.pool))];
  const ways = paths(all, money(tokenIn), money(tokenOut)).slice(0, 40);
  if (money(tokenIn) === money(tokenOut)) throw refuse(`${NET.native} dan W${NET.native} nilainya sama, nggak perlu di-swap.`);
  if (!ways.length) throw refuse("Nggak ada pool Uniswap v4/v3 buat jual token ini di X Layer.");
  const asked = new Map();
  const hop = (h, raw) => {
    const id = `${h.pool}:${h.zeroForOne}:${raw}`;
    if (!asked.has(id)) asked.set(id, (async () => {
      const v4 = h.pool.length === 66, [a, b] = h.zeroForOne ? [h.currency0, h.currency1] : [h.currency1, h.currency0];
      const data = v4 ? Q4.encodeFunctionData("quoteExactInputSingle", [[[h.currency0, h.currency1, h.fee, h.tickSpacing, h.hooks], h.zeroForOne, raw, "0x"]])
        : Q3.encodeFunctionData("quoteExactInputSingle", [[a, b, raw, h.fee, 0n]]);
      try { return (v4 ? Q4 : Q3).decodeFunctionResult("quoteExactInputSingle", await provider.call({ to: v4 ? NET.uniswap.quoterV4 : NET.uniswap.quoterV3, data }))[0]; }
      catch (e) { if (e?.say) throw e; return 0n; }                                  // this pool cannot take the trade
    })());
    return asked.get(id);
  };
  const priced = await Promise.all(ways.map(async path => {
    let out = amount;
    for (const h of path) { if (out <= 0n) break; out = await hop(h, out); }
    return { path, out };
  }));
  const best = priced.reduce((a, b) => b.out > a.out ? b : a);
  if (best.out <= 0n) throw refuse("Semua pool nolak jual token ini. Bisa jadi likuiditasnya kosong atau token-nya nggak boleh dijual.");
  // What the pools' own prices say, before any price impact. Their fee is known beforehand, so it does not count as loss.
  let fair = Number(amount);
  const slots = await Promise.all(best.path.map(h => L.readSlot0(h.pool, provider)));
  best.path.forEach((h, i) => {
    const p = (Number(slots[i].sqrtPriceX96) / 2 ** 96) ** 2, fee = h.fee === L.DYNAMIC_FEE ? slots[i].lpFee : h.fee;
    fair *= (h.zeroForOne ? p : 1 / p) * (1 - fee / 1e6);
  });
  if (!(fair > 0 && Number.isFinite(fair))) throw refuse("Harga pool belum kebaca, jadi batas rugi nggak bisa dicek.");
  return { path: best.path, out: best.out, lossPct: Math.max(0, (1 - Number(best.out) / fair) * 100),
    names: [short(tokenIn), ...best.path.map(h => short(h.zeroForOne ? h.currency1 : h.currency0)).slice(0, -1), short(tokenOut)] };
}

// One transaction: the router takes the token, walks the pools, and pays the wallet at least `least` or undoes everything.
export function build(best, tokenIn, tokenOut, amount, least, owner, deadline) {
  const cmds = [], inputs = [], add = (c, types, values) => { cmds.push(c); inputs.push(ab.encode(types, values)); };
  let hold = tokenIn;
  const need = t => {
    if (hold === t) return;
    add(t === WETH ? 0x0b : 0x0c, ["address", "uint256"], [THIS, t === WETH ? ALL : 0n]);      // WRAP_ETH / UNWRAP_WETH
    hold = t;
  };
  if (tokenIn !== ZERO) add(0x02, ["address", "address", "uint160"], [tokenIn, THIS, amount]);  // PERMIT2_TRANSFER_FROM
  for (const h of best.path) {
    const [a, b] = h.zeroForOne ? [h.currency0, h.currency1] : [h.currency1, h.currency0];
    need(a);
    if (h.pool.length === 66) {
      const step = ab.encode(["tuple(tuple(address,address,uint24,int24,address),bool,uint128,uint128,bytes)"], [[[h.currency0, h.currency1, h.fee, h.tickSpacing, h.hooks], h.zeroForOne, 0n, 0n, "0x"]]);
      add(0x10, ["bytes", "bytes[]"], ["0x0b060e", [ab.encode(["address", "uint256", "bool"], [a, ALL, false]), step, ab.encode(["address", "address", "uint256"], [b, THIS, 0n])]]);  // SETTLE, SWAP_EXACT_IN_SINGLE, TAKE
    } else add(0x00, ["address", "uint256", "uint256", "bytes", "bool"], [THIS, ALL, 0n, ethers.solidityPacked(["address", "uint24", "address"], [a, h.fee, b]), false]);              // V3_SWAP_EXACT_IN
    hold = b;
  }
  need(tokenOut);
  add(0x04, ["address", "address", "uint256"], [tokenOut, owner, least]);                       // SWEEP
  add(0x04, ["address", "address", "uint256"], [tokenIn, owner, 0n]);                           // and anything a thin pool did not take
  return { to: NET.uniswap.router, data: ROUTER.encodeFunctionData("execute", ["0x" + cmds.map(c => c.toString(16).padStart(2, "0")).join(""), inputs, deadline]), value: tokenIn === ZERO ? amount : 0n };
}

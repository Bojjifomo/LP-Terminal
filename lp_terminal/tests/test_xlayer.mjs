// X Layer: the same executor as Ink with its own addresses, and swaps through Uniswap's router instead of KyberSwap.
// A tiny local chain, a throwaway key, no real network. Run: node lp_terminal/tests/test_xlayer.mjs
import assert from "node:assert/strict";
import { createServer } from "node:http";
import https from "node:https";
import test, { after } from "node:test";

process.argv.push("--chain", "xlayer");
https.request = () => { throw Error("offline"); };                         // the public nodes are next in line: never reached from a test
let handle = () => null;
const server = createServer(async (req, res) => {
  let text = "";
  for await (const part of req) text += part;
  const body = JSON.parse(text), list = [body].flat();
  assert.ok(list.length <= 10, "the real nodes refuse more than 10 calls per request");
  const out = list.map(p => ({ jsonrpc: "2.0", id: p.id, ...(p.method === "eth_chainId" ? { result: "0xc4" } : handle(p.method, p.params)) }));
  res.setHeader("content-type", "application/json");
  res.end(JSON.stringify(Array.isArray(body) ? out : out[0]));
});
await new Promise(done => server.listen(0, "127.0.0.1", done));
after(() => { server.close(); server.closeAllConnections(); });
process.env.XLAYER_RPC_URL = `http://127.0.0.1:${server.address().port}`;
process.env.XLAYER_PRIVATE_KEY = "11".repeat(32);
globalThis.fetch = () => { throw Error("no aggregator is ever asked on X Layer"); };
const L = await import("../../ink_terminal/executor/lib.mjs"), U = await import("../../ink_terminal/executor/uniswap.mjs"), { run } = await import("../../ink_terminal/executor/ink.mjs");
const { ethers, ZERO, WETH, USDT0, USDC } = L, ab = ethers.AbiCoder.defaultAbiCoder();

const T = "0xcf" + "11".repeat(19), ME = new ethers.Wallet("0x" + "11".repeat(32)).address, E18 = 10n ** 18n;
const KEY = { currency0: ZERO, currency1: T, fee: 20000, tickSpacing: 200, hooks: ZERO }, POOL = L.v4PoolId(KEY), POOLS = JSON.stringify([{ pool: POOL, key: KEY }]);
const Q4 = ethers.id("quoteExactInputSingle(((address,address,uint24,int24,address),bool,uint128,bytes))").slice(0, 10);
const erc = new ethers.Interface(L.ERC20_ABI), sv = new ethers.Interface(L.V4_SV_ABI), sqrt = p => BigInt(Math.floor(Math.sqrt(p) * 2 ** 96));
const DOLLAR = 90;                                                       // one OKB

// One T is one OKB. `impact` is what the meme pool takes on top of its 2% fee.
function world({ impact = 0, limited = 0 } = {}) {
  const sent = [];
  handle = (method, [a]) => {
    if (limited > 0 && method === "eth_call") { limited--; return { error: { code: -32016, message: "over rate limit" } }; }
    if (method !== "eth_call") return { result: { eth_blockNumber: "0x64", eth_getBalance: ethers.toQuantity(E18), eth_getTransactionCount: "0x0" }[method] ?? null };
    const to = a.to.toLowerCase(), data = a.data || a.input, u = n => ab.encode(["uint256"], [n]);
    if (to === L.V4_SV) return { result: sv.encodeFunctionResult("getSlot0", [sqrt(1), 0, 0, 20000]) };
    if (data === "0x3850c7bd") {                                         // a hub: stable against stable, or a dollar (6) against WOKB (18)
      const hub = L.NET.uniswap.hubs.find(h => h[0] === to), p = hub[2] === WETH ? 1e12 / DOLLAR : 1;
      return { result: ab.encode(["uint160", "int24", "uint16", "uint16", "uint16", "uint8", "bool"], [sqrt(p), Math.floor(Math.log(p) / Math.log(1.0001)), 0, 0, 0, 68, true]) };
    }
    if (to === L.NET.uniswap.quoterV4) { assert.equal(data.slice(0, 10), Q4); const raw = BigInt("0x" + data.slice(10 + 64 * 7, 10 + 64 * 8)); return { result: ab.encode(["uint256", "uint256"], [raw * 98n / 100n * BigInt(100 - impact) / 100n, 1n]) }; }
    if (to === L.NET.uniswap.quoterV3) {
      const [from, into, raw] = ab.decode(["address", "address", "uint256", "uint24", "uint160"], "0x" + data.slice(10)), o = from.toLowerCase() === WETH, i = into.toLowerCase() === WETH;
      return { result: ab.encode(["uint256", "uint160", "uint32", "uint256"], [(o ? raw * BigInt(DOLLAR) / 10n ** 12n : i ? raw * 10n ** 12n / BigInt(DOLLAR) : raw) * 9995n / 10000n, 1n, 1, 1n]) };
    }
    const f = erc.parseTransaction({ data });
    if (f) return { result: erc.encodeFunctionResult(f.name, { symbol: ["TT"], decimals: [to === T || to === WETH ? 18 : 6], balanceOf: [to === T ? 10n * E18 : 0n], allowance: [1n << 200n], totalSupply: [1n] }[f.name]) };
    return { result: u(0n) };
  };
  return { sent };
}
const dry = { "dry-run": true, owner: ME };

test("X Layer has its own chain, key, coins and one dollar that sales end in", () => {
  assert.deepEqual([L.CHAIN_ID, L.NET.native, L.NET.env, L.SELL_TO, L.USDT0], [196, "OKB", "XLAYER", USDT0, "0x779ded0c9e1022225f8e0630b35a9b54be713736"]);
  assert.deepEqual(Object.values(L.V3_DEXS).map(d => d.key), ["uni-v3"]);
  assert.equal(L.quoteSide(ZERO, T), true);
  for (const [, a, b] of L.NET.uniswap.hubs) assert.ok(L.QUOTES.has(a) && L.QUOTES.has(b) && BigInt(a) < BigInt(b));
});

test("a meme coin is sold through its own pool and on to USDT0", async () => {
  world();
  const r = await run({ ...dry, action: "swap", token: T, pools: POOLS });
  assert.deepEqual([r.ok, r.dryRun, r.route[0], r.route[1], r.route.at(-1)], [true, true, T.slice(0, 8), "OKB", "USDT0"]);
  assert.ok(r.amountOutUsd > 870 && r.amountOutUsd < 885, String(r.amountOutUsd));          // 10 coins at $90, minus the 2% and 0.05% pool fees
  assert.ok(r.lossPct < 0.1, "a known pool fee is not a loss: " + r.lossPct);
});

test("a sale that would move the price too far is refused before anything is signed", async () => {
  world({ impact: 30 });
  await assert.rejects(run({ action: "swap", token: T, pools: POOLS, maxloss: "5" }), e => /30\.\d% dari harga pool/.test(e.say) && !e.sent);
});

test("a pool that is not what the list says it is, is not used", async () => {
  world();
  await assert.rejects(run({ ...dry, action: "swap", token: T, pools: JSON.stringify([{ pool: POOL, key: { ...KEY, fee: 100 } }]) }), e => /Nggak ada pool/.test(e.say));
  await assert.rejects(run({ ...dry, action: "swap", token: T }), e => /Nggak ada pool/.test(e.say));
});

test("a burst that hits the node's speed limit waits and asks again", async () => {
  world({ limited: 2 });                                                 // one read refused twice in a row
  assert.equal((await run({ ...dry, action: "swap", token: T, pools: POOLS })).ok, true);
});

test("routes never pass a coin twice and stop at three pools", () => {
  const all = [{ pool: POOL, ...KEY }, ...L.NET.uniswap.hubs.map(([pool, currency0, currency1, fee]) => ({ pool, currency0, currency1, fee, hooks: ZERO }))];
  const ways = U.paths(all, T, USDT0);
  assert.ok(ways.length >= 3 && ways.every(w => w.length <= 3 && w[0].pool === POOL && new Set(w.map(h => h.pool)).size === w.length));
});

test("the router's program: take the coin, swap, wrap in between, pay the wallet at least the floor", () => {
  const hub = L.NET.uniswap.hubs[0], path = [{ pool: POOL, ...KEY, zeroForOne: false }, { pool: hub[0], currency0: hub[1], currency1: hub[2], fee: hub[3], hooks: ZERO, zeroForOne: false }];
  const tx = U.build({ path }, T, USDT0, 5n, 777n, ME, 99), [cmds, inputs] = ab.decode(["bytes", "bytes[]", "uint256"], "0x" + tx.data.slice(10));
  assert.deepEqual([tx.to, tx.value, cmds], [L.NET.uniswap.router, 0n, "0x02100b000404"]);     // PERMIT2_TRANSFER_FROM, V4_SWAP, WRAP_ETH, V3_SWAP, SWEEP, SWEEP
  assert.deepEqual(ab.decode(["address", "address", "uint256"], inputs[4]).map(String), [ethers.getAddress(USDT0), ME, "777"]);
  assert.equal(ab.decode(["address"], inputs[5])[0].toLowerCase(), T);                        // leftovers come back too
  const buy = U.build({ path: [{ pool: hub[0], currency0: hub[1], currency1: hub[2], fee: hub[3], hooks: ZERO, zeroForOne: false }] }, ZERO, USDT0, 5n, 1n, ME, 99);
  assert.equal(buy.value, 5n);
  assert.ok(ab.decode(["bytes"], "0x" + buy.data.slice(10))[0].startsWith("0x0b00"), "native coin is wrapped, not pulled");
});

test("OKB, WOKB and dollars are never sold by cleanup", async () => {
  world();
  const r = await run({ ...dry, action: "cleanup", tokens: JSON.stringify([ZERO, WETH, USDT0, USDC].map(token => ({ token }))) });
  assert.deepEqual([r.ok, r.sold.length], [true, 0]);
});

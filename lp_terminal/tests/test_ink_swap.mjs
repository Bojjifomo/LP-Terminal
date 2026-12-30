// Ink: every swap ends in USDC, and one failing RPC node never looks like a rejected trade.
// A tiny local chain and a local KyberSwap. No real network, throwaway key. Run: node lp_terminal/tests/test_ink_swap.mjs
import assert from "node:assert/strict";
import { mkdtempSync, rmSync, writeFileSync } from "node:fs";
import { createServer } from "node:http";
import { tmpdir } from "node:os";
import path from "node:path";
import test, { after } from "node:test";

let handle = () => ({ result: "0x" });
const server = createServer(async (req, res) => {
  let text = "";
  for await (const part of req) text += part;
  const body = JSON.parse(text), out = [body].flat().map(p => ({ jsonrpc: "2.0", id: p.id, ...(p.method === "eth_chainId" ? { result: "0xdef1" } : handle(p.method, p.params)) }));
  res.setHeader("content-type", "application/json");
  res.end(JSON.stringify(Array.isArray(body) ? out : out[0]));
});
await new Promise(done => server.listen(0, "127.0.0.1", done));
after(() => { server.close(); server.closeAllConnections(); });
process.env.INK_RPC_URL = `http://127.0.0.1:${server.address().port}`;
process.env.INK_PRIVATE_KEY = "11".repeat(32);
const L = await import("../../ink_terminal/executor/lib.mjs"), { run } = await import("../../ink_terminal/executor/ink.mjs"), { ethers } = L;

const T = "0xcf" + "11".repeat(19), ME = new ethers.Wallet("0x" + "11".repeat(32)).address, ab = ethers.AbiCoder.defaultAbiCoder(), E18 = 10n ** 18n;
const erc = new ethers.Interface(L.ERC20_ABI), pm = new ethers.Interface(L.V4_PM_ABI), sv = new ethers.Interface(L.V4_SV_ABI);

// Pool USDT0 / T at one USDT0 per 1e18 raw T, one NFT in range. Closing it pays 50 T and 100 USDT0.
function world() {
  const key = { currency0: L.USDT0, currency1: T, fee: 3000, tickSpacing: 60, hooks: L.ZERO }, pool = L.v4PoolId(key), keyArr = [L.USDT0, T, 3000, 60, L.ZERO];
  const tick = 276324, sqrt = BigInt(Math.floor(1.0001 ** (tick / 2) * 2 ** 96)), u24 = x => BigInt.asUintN(24, BigInt(x));
  const bal = { ["0xee" + "22".repeat(19)]: E18, [T]: 7n * E18, [L.USDT0]: 5n, [L.USDC]: 9n }, asked = [], receipts = {};
  let block = 100, nonce = 0, queued = 0;
  const log = (address, to, v) => ({ address, topics: [ethers.id("Transfer(address,address,uint256)"), ethers.zeroPadValue(L.V4_PM, 32), ethers.zeroPadValue(to, 32)], data: ethers.toBeHex(v, 32) });
  handle = (method, [a, tag]) => {
    if (method === "eth_call") {
      const to = a.to.toLowerCase(), i = to === L.V4_PM ? pm : to === L.V4_SV ? sv : erc, f = i.parseTransaction({ data: a.data || a.input });
      if (!f) return { error: { code: 3, message: "execution reverted" } };
      const v = { poolKeys: () => keyArr, getSlot0: () => [sqrt, tick, 0, 3000], ownerOf: () => [ME], getPositionLiquidity: () => [10n ** 15n],
        getPoolAndPositionInfo: () => [keyArr, (u24(tick - 324 - 600) << 8n) | (u24(tick - 324 + 1200) << 32n)],
        symbol: () => ["TT"], decimals: () => [18], balanceOf: () => [bal[to]], allowance: () => [1n << 200n] }[f.name]();
      return { result: i.encodeFunctionResult(f.name, v) };
    }
    if (method === "eth_estimateGas" && blocked.has(a.data)) return { error: { code: 3, message: "execution reverted: Call failed", data: "0x" } };
    if (method === "eth_sendRawTransaction") {
      sends.push(ethers.Transaction.from(a).data);
      nonces.push(ethers.Transaction.from(a).nonce); queued = 0;
      const tx = ethers.Transaction.from(a), swap = tx.to.toLowerCase() === L.KYBER_ROUTER, out = asked.at(-1), logs = [];
      const pay = (t, v) => { bal[t] += v; logs.push(log(t, ME, v)); };
      if (swap) pay(out, 50000000n); else { pay(T, 50n * E18); pay(L.USDT0, 100000000n); }
      nonce++; block++;
      const at = { blockHash: ethers.toBeHex(block, 32), blockNumber: ethers.toQuantity(block), transactionIndex: "0x0", transactionHash: tx.hash };
      receipts[tx.hash] = { ...at, from: ME, to: tx.to, contractAddress: null, cumulativeGasUsed: "0x1", gasUsed: "0x1", effectiveGasPrice: "0x1", status: "0x1", type: "0x2", logsBloom: "0x" + "00".repeat(256),
        logs: logs.map((l, n) => ({ ...l, ...at, logIndex: ethers.toQuantity(n), removed: false })) };
      return { result: tx.hash };
    }
    return { result: { eth_blockNumber: ethers.toQuantity(block), eth_getBalance: ethers.toQuantity(E18), eth_getTransactionCount: ethers.toQuantity(tag === "pending" ? nonce + queued : nonce), eth_estimateGas: "0x5208",
      eth_gasPrice: "0x1", eth_maxPriorityFeePerGas: "0x1", eth_getTransactionReceipt: receipts[a] || null,
      eth_getBlockByNumber: { number: ethers.toQuantity(block), hash: ethers.toBeHex(block, 32), parentHash: ethers.toBeHex(1, 32), timestamp: "0x1", nonce: "0x0000000000000000", difficulty: "0x0", gasLimit: "0x1", gasUsed: "0x1", miner: ME, extraData: "0x", baseFeePerGas: "0x1", transactions: [] } }[method] ?? null };
  };
  let amountOut = "50000000", unpriced = 0, routes = () => null;
  const blocked = new Set(), sends = [], nonces = [];
  globalThis.fetch = async (url, init) => {
    const u = new URL(url);
    let data;
    if (init?.method === "POST") { const { routeSummary: s } = JSON.parse(init.body); data = { routerAddress: L.KYBER_ROUTER, amountOut: s.amountOut, transactionValue: "0", data: s.tag || "0x1234" }; }
    else {
      const q = Object.fromEntries(u.searchParams);
      asked.push(q.tokenOut);
      const priced = q.tokenIn !== T || unpriced-- <= 0;
      data = { routerAddress: L.KYBER_ROUTER, routeSummary: { ...q, amountInUsd: priced ? "50" : "0", amountOutUsd: "50", amountOut, gasUsd: "0", ...routes(q) } };
    }
    return { status: 200, json: async () => ({ code: 0, data }) };
  };
  return { pool, asked, bal, blocked, sends, nonces, count: (mined, waiting) => { nonce = mined; queued = waiting; }, pays: v => { amountOut = v; }, unpriced: n => { unpriced = n; }, routes: f => { routes = f; } };
}

test("swap and cleanup end in USDC", async () => {
  const w = world(), common = { "dry-run": true, owner: ME };
  assert.equal((await run({ ...common, action: "swap", token: T })).ok, true);
  await run({ ...common, action: "cleanup", tokens: JSON.stringify([{ token: T }, { token: L.USDT0 }]) });
  await run({ ...common, action: "swap", token: L.USDT0 });                       // leftover USDT0 can be turned into USDC too
  assert.deepEqual(w.asked, [L.USDC, L.USDC, L.USDC]);
});

test("close + swap sells to USDC although the pool is quoted in USDT0", async () => {
  const w = world(), r = await run({ action: "closeswap", pool: w.pool, ids: "1" });
  assert.equal(r.ok, true);
  assert.deepEqual(w.asked, [L.USDC]);
  assert.deepEqual([w.bal[L.USDC], r.swap.amountOut, r.txs.length], [50000009n, 50000000n, 2]);
});

test("the pool-based minimum still guards the USDC sale", async () => {
  const w = world();
  w.pays("40000000");                                                             // Kyber claims fair value, the pool says 20% less
  await assert.rejects(run({ action: "closeswap", pool: w.pool, ids: "1" }), /di bawah batas pool/);
});

// The sender of Ink and X Layer. One lost transaction with nonce 5 still waits at the node.
test("the first transaction takes the nonce of a lost open, and the next one leaves no gap", async () => {
  const dir = mkdtempSync(path.join(tmpdir(), "ink-")), w = world();
  process.env.LP_EXEC_TRACE = path.join(dir, "trace");
  try {
    for (const [mined, waiting, want] of [[5, 1, [5, 6]], [5, 0, [5, 6]], [6, 0, []]]) {
      w.nonces.length = 0;
      w.count(mined, waiting);
      writeFileSync(process.env.LP_EXEC_TRACE, "");
      process.env.LP_PREVIOUS_TX = JSON.stringify({ from: ME, nonce: 5, hashes: ["0x" + "a".repeat(64)] });
      const go = run({ action: "closeswap", pool: w.pool, ids: "1" });
      if (want.length) assert.equal((await go).ok, true); else await assert.rejects(go, { previous: true });
      assert.deepEqual(w.nonces, want);
    }
  } finally {
    delete process.env.LP_EXEC_TRACE; delete process.env.LP_PREVIOUS_TX;
    rmSync(dir, { recursive: true });
  }
});

// 2026-12-27: the best route went through calamari-fee pools, and the chain refused it every time.
const hop = (exchange, pool) => ({ exchange, pool });
const kyberLike = q => q.excludedSources === "calamari-fee" ? { tag: "0x02", amountOut: "49900000", route: [[hop("uniswap-v4", "0xb")]] }
  : q.includedSources ? { tag: "0x03", amountOut: "49800000", route: [[hop("uniswapv3", "0xc")]] }
  : q.onlyDirectPools ? { tag: "0x04", amountOut: "49000000", route: [[hop("uniswapv3", "0xd")]] }
  : { tag: "0x01", amountOut: "50000000", route: [[hop("calamari-fee", "0xa"), hop("uniswap-v4", "0xb")]] };

test("a refused route is replaced by the best one that passes", async () => {
  for (const [no, used] of [[["0x01"], "0x02"], [["0x01", "0x02"], "0x03"]]) {
    const w = world();
    w.routes(kyberLike);
    no.forEach(x => w.blocked.add(x));
    const r = await run({ action: "closeswap", pool: w.pool, ids: "1" });
    assert.deepEqual([r.ok, w.sends.length, w.sends[1]], [true, 2, used]);
  }
});

test("another route never gets around the pool-based minimum", async () => {
  const w = world();
  w.routes(q => ({ ...kyberLike(q), ...(Object.keys(q).length > 3 ? { amountOut: "40000000" } : {}) }));
  w.blocked.add("0x01");
  await assert.rejects(run({ action: "closeswap", pool: w.pool, ids: "1" }), e => e.kept === "TT" && /Semua rute swap ditolak/.test(e.say));
  assert.equal(w.sends.length, 1);                                               // only the close itself
});

test("a quote without a market price is asked again", async () => {
  const w = world();
  w.unpriced(1);
  assert.equal((await run({ action: "swap", token: T })).ok, true);
  assert.equal(w.sends.length, 1);
});

test("one token without a route does not stop the cleanup", async () => {
  const w = world();
  w.unpriced(99);
  const r = await run({ action: "cleanup", tokens: JSON.stringify([{ token: T, symbol: "TT" }, { token: L.WETH, symbol: "WETH" }, { token: "0xee" + "22".repeat(19), symbol: "EE" }]) });
  assert.deepEqual([r.ok, r.sold.map(x => x.symbol), r.left], [true, ["EE"], ["TT"]]);
});

test("re-entry still sells to the quote it reopens with", async () => {
  const w = world();
  await run({ action: "reenter", pool: w.pool, ids: "1" }).catch(() => {});
  assert.deepEqual(w.asked, [L.USDT0]);
});

test("pool minimum converts to USDC units", () => {
  assert.equal(L.usdcFloor(95000000n, 6, 1), 95000000n);
  assert.equal(L.usdcFloor(E18 / 2n, 18, 2000), 1000000000n);
  for (const bad of [0, NaN, null, Infinity]) assert.throws(() => L.usdcFloor(1n, 18, bad));
});

// ---- nodes ----
const reply = f => { const seen = [], node = async payload => [payload].flat().map(p => { if (p.method !== "eth_chainId") seen.push(p.method); return { id: p.id, ...(p.method === "eth_chainId" ? { result: "0xdef1" } : f(p)) }; }); node.seen = seen; return node; };
const flaky = () => reply(() => ({ error: { code: 19, message: "Temporary internal error. Please retry" } }));
const good = () => reply(() => ({ result: "0x01" }));
const dead = () => { const n = async () => { throw Error("500"); }; n.seen = []; return n; };
const call = p => p.call({ to: T, data: "0x" });

test("a read moves on when a node fails, for calls and gas estimates", async () => {
  for (const first of [flaky(), dead()]) {
    const p = await L.getProvider([first, good()]);
    assert.equal(await call(p), "0x01");
    assert.equal(await p.estimateGas({ to: T, from: ME }), 1n);
  }
});
test("a real revert is final and keeps its meaning", async () => {
  const second = good(), p = await L.getProvider([reply(() => ({ error: { code: 3, message: "execution reverted", data: "0x" } })), second]);
  await assert.rejects(call(p), { code: "CALL_EXCEPTION" });
  assert.equal(second.seen.length, 0);
});
test("only the failed part of a batch is asked again", async () => {
  const second = good(), p = await L.getProvider([reply(x => x.params[0].data === "0x02" ? { error: { code: 19, message: "busy" } } : { result: "0x0a" }), second]);
  assert.deepEqual(await Promise.all(["0x01", "0x02"].map(data => p.call({ to: T, data }))), ["0x0a", "0x01"]);
  assert.equal(second.seen.length, 1);
});
test("all nodes down is said in plain words", async () => {
  const p = await L.getProvider([flaky(), flaky()]);
  await assert.rejects(call(p), e => /RPC Ink lagi gangguan/.test(e.say));
  await assert.rejects(L.getProvider([dead()]), e => /RPC Ink lagi gangguan/.test(e.say));
});
test("a signed transaction is never passed to a second node", async () => {
  const a = flaky(), b = good(), p = await L.getProvider([a, b]);
  await assert.rejects(p.send("eth_sendRawTransaction", ["0x00"]));
  assert.deepEqual([a.seen, b.seen], [["eth_sendRawTransaction"], []]);
});
test("a node on another chain is never believed", async () => {
  const wrong = async payload => [payload].flat().map(p => ({ id: p.id, result: "0x1" }));
  assert.equal(await call(await L.getProvider([wrong, good()])), "0x01");
  await assert.rejects(L.getProvider([wrong]));
});

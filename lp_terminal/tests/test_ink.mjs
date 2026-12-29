// Ink executor maths and refusals. No network, no keys. Run: node lp_terminal/tests/test_ink.mjs
import assert from "node:assert/strict";
import test from "node:test";
import * as L from "../../ink_terminal/executor/lib.mjs";
import { nativeReceived, received } from "../../ink_terminal/executor/ink.mjs";

import { gaugeHolding, pending, rewardsIn, stakedOf } from "../../ink_terminal/executor/gauge.mjs";

const T = "0x" + "11".repeat(20), ME = "0x" + "22".repeat(20);
const meta = (quoteIs0, tick = 1000, tickSpacing = 60) => ({ tick, tickSpacing, quoteIs0, quoteDec: 18, quoteSymbol: "ETH" });

for (const is0 of [true, false]) test(`ladder sits below spot, quote is token${is0 ? 0 : 1}`, () => {
  for (const [tick, sp] of [[1000, 60], [-150000, 200], [7, 1]]) {
    const p = L.buildLadder(meta(is0, tick, sp), 300, 3, 0, 40, 1500);
    assert.equal(p.slices.reduce((s, x) => s + BigInt(x.raw), 0n), BigInt(p.totalRaw));
    assert.equal(p.total, 0.2);
    for (const s of p.slices) {
      assert.ok(is0 ? s.tickLower > tick : s.tickUpper < tick, "quote only");
      assert.ok(s.tickLower % sp === 0 && s.tickUpper % sp === 0 && s.tickLower < s.tickUpper);
      assert.deepEqual(L.amountsOf(L.liquidityFor(BigInt(s.raw), s.tickLower, s.tickUpper, is0), tick, s.tickLower, s.tickUpper).map(x => x > 0), [is0, !is0]);
    }
    assert.ok(BigInt(p.slices[2].raw) > BigInt(p.slices[0].raw), "bigger further down");
    assert.ok(Math.abs(p.realEnd - 40) < 2, String(p.realEnd));
  }
});

test("ladder refuses bad shapes in plain words", () => {
  for (const a of [[100, 0, 0, 40], [100, 3, 50, 40], [100, 3, 0, 99], [0, 3, 0, 40]]) assert.throws(() => L.buildLadder(meta(true), a[0], a[1], a[2], a[3], 1), e => Boolean(e.say));
});

test("re-entry keeps widths, spends everything, stays one-sided", () => {
  const olds = [{ tickLower: 0, tickUpper: 600, liquidity: 10n ** 20n }, { tickLower: 600, tickUpper: 1800, liquidity: 10n ** 20n }];
  for (const is0 of [true, false]) {
    const r = L.mirrorRanges(olds, 5000, 60, is0, 10n ** 18n);
    assert.deepEqual(r.map(x => x.tickUpper - x.tickLower).sort((a, b) => a - b), [600, 1200]);
    assert.equal(r.reduce((s, x) => s + BigInt(x.raw), 0n), 10n ** 18n);
    assert.ok(r.every(x => is0 ? x.tickLower > 5000 : x.tickUpper < 5000));
  }
});

test("v4 position info decodes signed ticks", () => {
  const info = (BigInt.asUintN(24, -120n) << 8n) | (BigInt.asUintN(24, 60n) << 32n);
  assert.deepEqual(L.decodeV4Ticks(info), { tickLower: -120, tickUpper: 60 });
});

test("hooks that run on add or remove liquidity are blocked, swap-only hooks are not", () => {
  const h = flags => "0x" + "0".repeat(36) + flags.toString(16).padStart(4, "0");
  for (const bit of [0x800, 0x400, 0x200, 0x100, 0x2, 0x1]) assert.ok(L.hookTouchesLp(h(bit)), bit.toString(16));
  assert.equal(L.hookTouchesLp(h(0x10cc)), false);
  assert.equal(L.hookTouchesLp(L.ZERO), false);
});

test("swap route must match the order, the pinned router and the loss limit", () => {
  const s = { tokenIn: T, tokenOut: L.USDT0, amountIn: "1000", amountInUsd: "100", amountOutUsd: "97" }, go = (o = {}, router = L.KYBER_ROUTER, max = 5) => () => L.checkRoute({ ...s, ...o }, router, T, L.USDT0, 1000n, max);
  assert.doesNotThrow(go());
  assert.throws(go({}, T));
  assert.throws(go({ tokenOut: T }));
  assert.throws(go({ amountIn: "999" }));
  assert.throws(go({ amountOutUsd: "90" }), e => /Route rugi/.test(e.say));
  assert.throws(go({ amountOutUsd: "0" }), e => Boolean(e.say));
});

test("ETH price needs two pools that agree", () => {
  assert.ok(L.agreedPrice([1500, 1510]) > 1499);
  assert.throws(() => L.agreedPrice([1500, 1700]));
});

test("quote side follows the fixed ranking", () => {
  assert.equal(L.quoteSide(L.ZERO, T), true);              // true = token0 is what the ladder is paid in
  assert.equal(L.quoteSide(L.USDT0, L.WETH), true);
  assert.equal(L.quoteSide(L.WETH, L.USDC), false);
  assert.throws(() => L.quoteSide(T, ME), e => Boolean(e.say));
});

test("token proceeds count only this token, both ways", () => {
  const topic = L.ethers.id("Transfer(address,address,uint256)"), pad = a => L.ethers.zeroPadValue(a, 32), log = (address, from, to, v) => ({ address, topics: [topic, pad(from), pad(to)], data: L.ethers.toBeHex(v, 32) });
  assert.equal(received([log(T, L.WETH, ME, 50), log(T, ME, L.WETH, 20), log(L.WETH, T, ME, 9)], T, ME), 30n);
});

test("native proceeds add back L2 gas and the L1 fee, tolerate dust, refuse a real shortfall", async () => {
  const provider = (after, l1Fee = "0x5") => ({ send: async (m, [, block]) => m === "eth_getTransactionReceipt" ? { blockNumber: "0x10", gasUsed: "0xa", effectiveGasPrice: "0x2", l1Fee } : block === "0x10" ? after : "0xde0b6b3a7640000" });
  const base = 10n ** 18n, hex = x => "0x" + x.toString(16), rc = { hash: "0x1" }, now = async () => {};
  assert.equal(await nativeReceived(rc, ME, provider(hex(base + 100n - 25n)), now), 100n);
  assert.equal(await nativeReceived(rc, ME, provider(hex(base - 26n)), now), 0n);
  await assert.rejects(nativeReceived(rc, ME, provider(hex(base - 10n ** 15n)), now));
});

// ---- staked NFTs ----
const { ethers } = L, G1 = "0x" + "33".repeat(20), RWD = "0x" + "44".repeat(20), AERO = Object.entries(L.V3_DEXS).find(([, d]) => d.key === "aero-v3");
const pad = a => ethers.zeroPadValue(a, 32), xfer = (token, to, n) => ({ address: token, topics: [ethers.id("Transfer(address,address,uint256)"), pad(G1), pad(to)], data: ethers.toBeHex(n, 32) });
const chainWith = (answers, simulate) => {
  const mc = new ethers.Interface(["function aggregate3((address target, bool allowFailure, bytes callData)[] calls) view returns ((bool success, bytes returnData)[])"]);
  return { _isProvider: true, getNetwork: async () => ({ chainId: 57073n }), resolveName: async n => n, send: simulate,
    call: async tx => mc.encodeFunctionResult("aggregate3", [mc.decodeFunctionData("aggregate3", tx.data)[0].map(c => { const a = answers(c.target.toLowerCase(), c.callData.slice(0, 10), c.callData); return [a != null, a ?? "0x"]; })]) };
};
const id4 = s => ethers.id(s).slice(0, 10), word = v => ethers.toBeHex(v, 32), abi = ethers.AbiCoder.defaultAbiCoder();

test("staked NFTs are found through every gauge", async () => {
  const p = chainWith((to, f) => f === id4("allPoolsLength()") ? word(to === AERO[0] ? 2 : 0) : f === id4("allPools(uint256)") ? pad(T) : f === id4("gauge()") ? (to === T ? pad(G1) : null)
    : f === id4("stakedValues(address)") ? abi.encode(["uint256[]"], [[7n, 9n]]) : null);
  const got = await stakedOf(ME, p);
  assert.deepEqual(got.slice(0, 2).map(x => [x.id, x.gauge, x.dex.key]), [[7n, G1, "aero-v3"], [9n, G1, "aero-v3"]]);
  await assert.rejects(stakedOf(ME, chainWith(() => null)), "an unread list is not an empty one");
});

test("only the pool's own gauge may hold the NFT, and only for this wallet", async () => {
  const m = { pool: T, dex: AERO[1] }, p = mine => chainWith((to, f) => f === id4("gauge()") ? pad(G1) : f === id4("stakedContains(address,uint256)") ? word(mine) : null);
  assert.equal(await gaugeHolding(m, 7n, G1, ME, p(1)), G1);
  assert.equal(await gaugeHolding(m, 7n, G1, ME, p(0)), null);
  assert.equal(await gaugeHolding(m, 7n, RWD, ME, p(1)), null);
});

test("reward: asked where the gauge answers, else read from a replayed withdrawal, else unknown", async () => {
  const m = { token0: T, token1: L.WETH }, velo = chainWith((to, f) => f === id4("earned(address,uint256)") ? word(5) : pad(RWD));
  assert.deepEqual(await pending(m, G1, 7n, ME, velo), [{ token: RWD, raw: "5" }]);
  const sim = status => async method => { assert.equal(method, "eth_simulateV1"); return [{ calls: [{ status, logs: [xfer(RWD, ME, 8n), xfer(T, ME, 99n), xfer(RWD, G1, 3n)] }] }]; };
  assert.deepEqual(await pending(m, G1, 7n, ME, chainWith(() => null, sim("0x1"))), [{ token: RWD, raw: "8" }]);
  assert.equal(await pending(m, G1, 7n, ME, chainWith(() => null, sim("0x0"))), null);
  assert.deepEqual(rewardsIn([xfer(RWD, ME, 1n), xfer(RWD, ME, 2n)], m, ME), [{ token: RWD, raw: "3" }]);
});

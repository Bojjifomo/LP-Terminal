// The BNB executor from start to end with a pretend chain: the price falls and the clock runs while a ladder closes. Nothing is sent.
import test from "node:test";
import assert from "node:assert/strict";
import { spawnSync } from "node:child_process";
import { copyFileSync, mkdirSync, mkdtempSync, readFileSync, rmSync, symlinkSync, writeFileSync } from "node:fs";
import { tmpdir } from "node:os";
import { dirname, join } from "node:path";
import { fileURLToPath } from "node:url";
import { nodeTrouble, provenUnsent, readTwice, saleSlippage, signedSales, slippageAbove } from "../sale.mjs";
import { referencePrice } from "../swap.mjs";

const evm = join(dirname(fileURLToPath(import.meta.url)), "..");
const FAKE = `
import { ethers as real } from "REAL";
import { appendFileSync } from "node:fs";
const S = JSON.parse(process.env.SCENE), ME = "0x" + "11".repeat(20), BASE = "0x" + "22".repeat(20), USDT = "0x55d398326f99059ff775485246999027b3197955";
let clock = 1800000000000, tick = S.tick ?? -1000, txs = 0, minted = 900;
Date.now = () => clock;
const bal = { [BASE]: 0n, [USDT]: 10n ** 18n };
const E18 = 10n ** 18n, word = a => real.zeroPadValue(a, 32), id = real.id("Transfer(address,address,uint256)");
const move = (t, v) => { bal[t] += v; return { address: t, topics: [id, word("0x" + "33".repeat(20)), word(ME)], data: real.toBeHex(v, 32) }; };
const px = () => 1.0001 ** tick, note = o => appendFileSync(process.env.NOTES, JSON.stringify({ now: clock / 1000, tick, ...o }) + "\\n");
function tx(name, logs, deadline) {
  note({ tx: name, deadline });
  if (deadline && deadline < clock / 1000) throw Error("Transaction too old");
  const hash = real.keccak256(real.toBeHex(++txs, 32));
  clock += 30000; tick -= S.fall ?? 0;
  return { hash, wait: async () => ({ hash, status: 1, logs }) };
}
const sick = m => { if ((S.down || []).includes(m)) throw Object.assign(Error("429"), { code: "SERVER_ERROR" }); if ((S.no || []).includes(m)) throw Object.assign(Error("no"), { code: "CALL_EXCEPTION", data: "0x1234" }); };
class Contract {
  constructor(a) {
    a = String(a).toLowerCase(); const npm = a === "0x46a15b0b27311cedf172ab29e4f4766fbe7f4364";
    const f = {
      factory: () => "0x0bfbcf9fa4f9c56b0f40a671ad40e0805a091865", token0: () => BASE, token1: () => USDT, fee: () => 2500n, tickSpacing: () => 50n,
      slot0: () => ({ tick: BigInt(tick), sqrtPriceX96: BigInt(Math.floor(1.0001 ** (tick / 2) * 2 ** 96)) }),
      symbol: () => a === BASE ? "MEME" : "USDT", decimals: () => 18n, totalSupply: () => E18, allowance: () => 10n ** 60n,
      balanceOf: () => a in bal ? bal[a] : npm ? BigInt(S.ids ?? 0) : 0n, tokenOfOwnerByIndex: (o, i) => BigInt(i) + 1n, nextTokenId: () => 1n, getPool: () => "0x" + "44".repeat(20),
      positions: () => ({ token0: BASE, token1: USDT, fee: 2500n, tickLower: -900n, tickUpper: -800n, liquidity: 10n ** 22n, tokensOwed0: 0n, tokensOwed1: 0n }),
      decreaseLiquidity: p => tx("decrease", [], p.deadline),
      collect: () => tx("collect", [move(BASE, 100n * E18), move(USDT, E18)]), burn: () => tx("burn", []),
      mint: p => tx("mint", [{ address: a, topics: [id, real.ZeroHash, word(ME), real.toBeHex(++minted, 32)], data: "0x" }], p.deadline),
    };
    return new Proxy({}, { get: (_, m) => { if (m === "then") return undefined; const g = async (...x) => { sick(m + (npm ? ":npm" : "")); return f[m](...x); };
      g.staticCall = async () => { sick(m); return { amount0: 0n, amount1: 0n }; }; return g; } });
  }
}
class JsonRpcProvider {
  async getBlockNumber() { return 1; } async getBalance() { return E18; } async getTransactionCount() { return txs; }
  async broadcastTransaction(raw) { const got = S.got; note({ sale: got }); const t = tx("sell", [move(USDT, BigInt(got))]); const hash = real.keccak256(raw); return { ...t, hash, wait: async () => ({ ...(await t.wait()), hash }) }; }
}
class Wallet { constructor(k, p) { this.address = ME; this.provider = p; } async populateTransaction(r) { return r; } async signTransaction(r) { return real.toBeHex(r.nonce + 5000, 32); } }
export const ethers = { ...real, Contract, JsonRpcProvider, Wallet };
globalThis.fetch = async (url, o) => ({ json: async () => {
  if (String(url).includes("dexscreener")) return [{ priceUsd: "600" }];
  const sold = BigInt(new URL(url).searchParams.get("amountIn") || S.sold); S.sold = String(sold);
  const q = BigInt(Math.floor(Number(sold / 10n ** 12n) / 1e6 * px() * (S.pays ?? 0.99) * 1e6)) * 10n ** 12n, r = "0x" + "55".repeat(20);
  if (o?.method !== "POST") return { code: 0, data: { routerAddress: r, routeSummary: { tokenIn: BASE, tokenOut: USDT, amountIn: String(sold), amountOut: String(q) } } };
  S.got = String(q); note({ slippageBps: JSON.parse(o.body).slippageTolerance });
  return { code: 0, data: { routerAddress: r, data: "0x00", amountOut: String(q) } };
} });
`;

function run(scene, args) {
  const dir = mkdtempSync(join(tmpdir(), "lp-sale-"));
  try {
    const at = join(dir, "executors", "evm");
    mkdirSync(at, { recursive: true });
    for (const f of ["bnb_v3.mjs", "bnb_rpc.mjs", "safety.mjs", "sale.mjs"]) copyFileSync(join(evm, f), join(at, f));
    copyFileSync(join(evm, "..", "trace.mjs"), join(dir, "executors", "trace.mjs"));
    writeFileSync(join(at, "package.json"), '{"type":"module"}');
    writeFileSync(join(at, "bnb_v3.mjs"), readFileSync(join(at, "bnb_v3.mjs"), "utf8").replace('from "ethers"', 'from "./fake.mjs"'));
    writeFileSync(join(at, "fake.mjs"), FAKE.replace("REAL", new URL(import.meta.resolve("ethers")).href));
    const notes = join(dir, "notes"), trace = join(dir, "trace");
    writeFileSync(notes, ""); writeFileSync(trace, "");
    const r = spawnSync(process.execPath, [join(at, "bnb_v3.mjs"), ...args], { encoding: "utf8", timeout: 30000,
      env: { ...process.env, SCENE: JSON.stringify(scene), NOTES: notes, LP_EXEC_TRACE: trace, BNB_PRIVATE_KEY: "1".repeat(64) } });
    return { out: JSON.parse(r.stdout.trim().split("\n").at(-1)), notes: readFileSync(notes, "utf8").split("\n").filter(Boolean).map(l => JSON.parse(l)) };
  } finally { rmSync(dir, { recursive: true, force: true }); }
}
const POOL = "0x" + "44".repeat(20), IDS = ["--pool", POOL, "--ids", "1,2,3,4,5", "--maxloss", "5"];

test("a dump during the closes still sells the token", () => {
  const { out, notes } = run({ fall: 60 }, ["--action", "closeswap", ...IDS, "--slippage", "1"]);
  assert.equal(out.ok, true, JSON.stringify(out));
  assert.equal(notes.filter(n => n.tx === "sell").length, 1);
});
test("a wide slippage setting sells inside the limits instead of stopping after the close", () => {
  const { out, notes } = run({}, ["--action", "closeswap", ...IDS, "--slippage", "8"]);
  assert.equal(out.ok, true, JSON.stringify(out));
  const bps = notes.find(n => n.slippageBps).slippageBps;
  assert(bps > 300 && bps <= 500, String(bps));
});
test("a route that pays less than the loss limit is still refused", () => {
  const { out, notes } = run({ pays: 0.9 }, ["--action", "closeswap", ...IDS, "--slippage", "5"]);
  assert.equal(out.ok, false);
  assert.equal(notes.filter(n => n.tx === "sell").length, 0);
});
test("a slow re-entry of five slices opens every slice again", () => {
  const { out, notes } = run({}, ["--action", "reenter", ...IDS, "--slippage", "1"]);
  assert.equal(out.ok, true, JSON.stringify(out));
  assert.equal(out.positions.length, 5);
  for (const n of notes.filter(n => n.deadline)) assert(n.deadline - n.now > 60, n.tx);
});
test("a claim reports what it paid", () => {
  const { out } = run({ tick: 0 }, ["--action", "claim", "--pool", POOL, "--ids", "1", "--slippage", "1"]);
  assert.equal(out.claimedUsd, 101);
});
test("a start below the price is a negative number for this executor", () => {
  const { out } = run({}, ["--action", "plan", "--pool", POOL, "--usd", "100", "--slices", "5", "--top", "-10.0", "--bottom", "60"]);
  assert.deepEqual([out.plan.slices[0].pctTop, out.plan.slices.at(-1).pctBottom], [-10, -60]);
});
test("a position the node did not answer for makes the portfolio partial, a contract that says no does not", () => {
  const read = scene => run({ ids: 2, ...scene }, ["--action", "portfolio", "--owner", "0x" + "11".repeat(20)]).out;
  assert.deepEqual([read({}).partial, read({}).rows.length], [false, 1]);
  for (const down of ["balanceOf:npm", "tokenOfOwnerByIndex:npm", "positions:npm", "collect"]) assert.equal(read({ down: [down] }).partial, true, down);
  assert.equal(read({ no: ["positions:npm"] }).partial, false);
});

test("Robinhood cleanup says ok only when everything sold, and stops when a sale is not certain", () => {
  const clean = sales => {
    const dir = mkdtempSync(join(tmpdir(), "lp-clean-"));
    try {
      mkdirSync(join(dir, "rh"));
      copyFileSync(join(evm, "rh", "cleanup.mjs"), join(dir, "rh", "cleanup.mjs"));
      copyFileSync(join(evm, "sale.mjs"), join(dir, "sale.mjs"));
      writeFileSync(join(dir, "trace"), "");
      writeFileSync(join(dir, "rh", "lib.mjs"), `export const args = () => ({ tokens: process.env.LIST }), USDG = "u", WETH = "w", ZERO = "z";
        export const done = o => console.log(JSON.stringify(o)), fail = e => { throw e; }, pickTradeProvider = async () => ({}), loadSigner = () => ({ address: "me", provider: {} }), balanceOf = async () => 9;`);
      writeFileSync(join(dir, "rh", "swap.mjs"), `const todo = JSON.parse(process.env.SALES);
        export async function sellToken() { const s = todo.shift(); if (s.error) throw Object.assign(Error(s.error), s); return { ...s, left: BigInt(s.left || 0), received: 1n, toJSON: undefined, note: "" }; }`);
      const list = sales.map((_, i) => ({ token: "t" + i, symbol: "T" + i, pool: "p", valueUsd: 50 }));
      const r = spawnSync(process.execPath, ["--import", "data:text/javascript,BigInt.prototype.toJSON=function(){return String(this)}", join(dir, "rh", "cleanup.mjs")], { encoding: "utf8",
        env: { ...process.env, LIST: JSON.stringify(list), SALES: JSON.stringify(sales), LP_EXEC_TRACE: join(dir, "trace") } });
      const out = JSON.parse(r.stdout.trim().split("\n").at(-1));
      return [out.ok, out.sent, out.requiresAttention, out.tokens.length, r.status];
    } finally { rmSync(dir, { recursive: true, force: true }); }
  };
  const sold = { hash: "h" }, thin = { error: "pool too thin" }, lost = { error: "Submission unknown", sent: true, hash: "x" };
  assert.deepEqual(clean([sold, sold]), [true, undefined, undefined, 2, 0]);
  assert.deepEqual(clean([thin, thin]), [false, false, undefined, 2, 1]);
  assert.deepEqual(clean([thin, sold]), [false, true, true, 2, 1]);
  assert.deepEqual(clean([{ hash: "h", left: 5 }]), [false, true, true, 1, 1]);
  assert.deepEqual(clean([lost, sold]), [false, true, true, 1, 1]);
});

test("slippage never goes wider than asked or under the floor", () => {
  assert.equal(saleSlippage(8), 5);
  assert.equal(slippageAbove(1000n, 980n, 1), 1);
  assert.equal(slippageAbove(1000n, 980n, 5), 2);
  assert.throws(() => slippageAbove(980n, 980n, 1));
});
test("a sale counts as not sent only when the trace proves it", () => {
  const dir = mkdtempSync(join(tmpdir(), "lp-trace-")), file = join(dir, "t");
  try {
    writeFileSync(file, '{"hash":"a","confirmed":false}\n{"hash":"a","confirmed":true}\n');
    const before = signedSales(file);
    writeFileSync(file, '{"hash":"b","approve":true}\n{"hash":"b","confirmed":true}\n', { flag: "a" });
    assert.equal(provenUnsent(Error("would revert"), before, signedSales(file)), true);
    assert.equal(provenUnsent({ sent: true }, before, signedSales(file)), false);
    writeFileSync(file, '{"hash":"c","confirmed":false}\n', { flag: "a" });
    assert.equal(provenUnsent(Error("balance read failed"), before, signedSales(file)), false);
    assert.equal(provenUnsent(Error("x"), signedSales(""), signedSales("")), false);
  } finally { rmSync(dir, { recursive: true, force: true }); }
});
test("one more read after trouble with the node, none after a refusal", async () => {
  let n = 0;
  assert.equal(await readTwice(async () => { if (!n++) throw Error("429"); return 7; }, 0), 7);
  n = 0;
  await assert.rejects(readTwice(async () => { n++; throw Object.assign(Error("x"), { code: "CALL_EXCEPTION", data: "0x12" }); }, 0));
  assert.equal(n, 1);
  assert.equal(nodeTrouble({ code: "CALL_EXCEPTION", data: null, info: { error: { message: "limit exceeded" } } }), true);
});
test("a token without a pool gets its reference from the deepest pair, and none from a tiny one", async () => {
  const token = "0x" + "66".repeat(20), USDC = (await import("../lib.mjs")).USDC;
  const pr = { call: async () => "0x" + (18).toString(16).padStart(64, "0") };
  const get = liq => async () => ({ json: async () => [{ baseToken: { address: token }, priceUsd: "2", liquidity: { usd: liq } }, { baseToken: { address: token }, priceUsd: "9", liquidity: { usd: 10 } }] });
  const ask = liq => referencePrice(pr, { desc: null, token, quote: USDC, amount: 3n * 10n ** 18n }, get(liq));
  assert.equal(Math.round(await ask(5000)), 6e6);
  assert.equal(await ask(500), 0);
});

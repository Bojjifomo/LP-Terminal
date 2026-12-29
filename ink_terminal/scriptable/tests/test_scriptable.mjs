// "Ink Portfolio" (iPhone) against a made-up Ink chain, no network. Its maths and addresses are
// checked against the terminal's own executor/lib.mjs.
// Run: node ink_terminal/scriptable/tests/test_scriptable.mjs  (needs lp_terminal/executors/evm/node_modules)
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { dirname, join } from "node:path";
import { fileURLToPath } from "node:url";
import { runScript as run, tableText, widgetHtml } from "../../../elysium_terminal/scriptable/tests/shim.mjs";
import * as L from "../../executor/lib.mjs";

const FILE = join(dirname(fileURLToPath(import.meta.url)), "..", "Ink Portfolio.js"), SRC = readFileSync(FILE, "utf8");
const ME = "0x" + "ab".repeat(20), OTHER = "22".repeat(20), TKN = "0x" + "11".repeat(20), POOL3 = "0x" + "33".repeat(20);
const runScript = async (opts = {}) => {
  globalThis.__INK_NO_MAIN__ = !!opts.expose;
  try { return await run(FILE, { name: "Ink Portfolio", ...opts }); } finally { globalThis.__INK_NO_MAIN__ = false; }
};
const NAMES = ["RPCS", "V3_DEXS", "V4_PM", "V4_SV", "MULTICALL3", "USDT0", "USDC", "USDG", "WETH", "ETH_POOLS", "sel", "keccakHex", "word", "addrWord", "amountsOf", "ethFrom",
  "sideOf", "ownerScanCode", "validWallet", "rangeChanges", "depositOf", "money", "tradesOf", "analyse"];
const x = (await runScript({ expose: NAMES, fetchImpl: () => { throw new Error("network"); } })).exposed;
const { sel, word, addrWord } = x;
const close = (a, b, rel = 1e-9) => assert.ok(Math.abs(a - b) <= Math.abs(b) * rel + 1e-9, `${a} != ${b}`);
let n = 0;
const test = async (name, fn) => { await fn(); n++; console.log("ok", name); };

// ------------------------------------------------ enough EVM for the ownerOf loop
function evm(hex, ownerOf) {
  const b = Buffer.from(hex.slice(2), "hex"), mem = Buffer.alloc(1 << 16), s = [], M = (1n << 256n) - 1n;
  const pop = () => { assert.ok(s.length, "stack underflow"); return s.pop(); }, rd = (o, l) => BigInt("0x" + mem.toString("hex", o, o + l)), wr = (o, v) => mem.write(word(v), o, "hex");
  for (let pc = 0; ; pc++) {
    const op = b[pc];
    if (op >= 0x60 && op <= 0x7f) { const l = op - 0x5f; s.push(BigInt("0x" + b.toString("hex", pc + 1, pc + 1 + l))); pc += l; }
    else if (op >= 0x80 && op <= 0x8f) { assert.ok(s.length >= op - 0x7f); s.push(s[s.length - (op - 0x7f)]); }
    else if (op === 0x90) { const a = pop(), c = pop(); s.push(a, c); }
    else if (op === 0x01) s.push((pop() + pop()) & M);
    else if (op === 0x03) { const a = pop(); s.push((a - pop()) & M); }
    else if (op === 0x10) { const a = pop(); s.push(a < pop() ? 1n : 0n); }
    else if (op === 0x14) s.push(pop() === pop() ? 1n : 0n);
    else if (op === 0x15) s.push(pop() ? 0n : 1n);
    else if (op === 0x50) pop();
    else if (op === 0x51) s.push(rd(Number(pop()), 32));
    else if (op === 0x52) { const o = Number(pop()); wr(o, pop()); }
    else if (op === 0x57) { const d = Number(pop()); if (pop()) { assert.equal(b[d], 0x5b, "bad jump"); pc = d; } }
    else if (op === 0x5a) s.push(1n);
    else if (op === 0xfa) {
      pop(); const to = pop(), i = Number(pop()), l = pop(), o = Number(pop()); pop();
      assert.equal(word(to), addrWord(x.V4_PM)); assert.equal(l, 36n); assert.equal(rd(i, 4), BigInt("0x" + sel("ownerOf(uint256)")));
      const own = ownerOf(rd(i + 4, 32));
      if (own) wr(o, BigInt("0x" + own));
      s.push(own ? 1n : 0n);
    } else if (op === 0xf3) { const o = Number(pop()); return "0x" + mem.toString("hex", o, o + Number(pop())); }
    else assert.equal(op, 0x5b, "opcode " + op.toString(16));
    assert.ok(s.length < 1000, "stack grows");
  }
}

// ------------------------------------------------ a small Ink
// Token TKN (18) / USDC (6). v4 ladder of two NFTs minted at block 500, one Aerodrome NFT at 700.
const T0 = -276324, HEAD = 100000, NEXT = 40000;                 // TKN = $1 at tick -276324
const KEY = [TKN, x.USDC, 10000, 200, "0x" + "00".repeat(20)];
const keyWords = addrWord(KEY[0]) + addrWord(KEY[1]) + word(KEY[2]) + word(KEY[3]) + addrWord(KEY[4]), POOL4 = "0x" + x.keccakHex(keyWords);
const liq = 10n ** 15n;
function chain(over = {}) {
  const c = {
    tick: T0 - 700, ethTick: 202500, ethTick2: 202500, broken: new Set(), down: false, calls: [],
    v4: { 150: { lo: T0 - 1000, hi: T0 - 600, at: 500 }, 151: { lo: T0 - 600, hi: T0 - 200, at: 500 } },
    v3: { 77: { lo: T0 - 1000, hi: T0 - 200, at: 700 } }, usdc: 5n, ...over };
  const w = (...v) => v.map(word).join("");
  const read = (to, data, block) => {
    const s = data.slice(0, 8), a = data.slice(8), is = sig => s === sel(sig), id = () => String(BigInt("0x" + a.slice(0, 64)));
    if (c.broken.has(to + ":" + s) || c.broken.has(to + ":" + s + ":" + a.slice(0, 64))) return null;
    if (is("getBlockNumber()")) return w(HEAD);
    if (is("getCurrentBlockTimestamp()")) return w(Math.floor(Date.now() / 1000) - 36000);
    if (is("getEthBalance(address)")) return w(10n ** 17n);
    if (is("symbol()")) return w(32, 3) + Buffer.from("TKN").toString("hex").padEnd(64, "0");
    if (is("decimals()")) return w(18);
    if (is("totalSupply()")) return w(10n ** 24n);
    if (is("fee()")) return w(3000);
    if (is("slot0()") || is("getSlot0(bytes32)")) {
      const pool = to === x.V4_SV ? "0x" + a.slice(0, 64) : to;
      if (pool === x.ETH_POOLS[0]) return w(1, c.ethTick, 0, 0);
      if (pool === x.ETH_POOLS[1]) return w(1, c.ethTick2, 0, 0);
      return w(1, block < HEAD ? T0 : c.tick, 0, 10000);         // opened at $1, price moved since
    }
    if (is("balanceOf(address)")) {
      if (to === x.V4_PM) return w(Object.keys(c.v4).length);
      if (to === x.V3_DEXS[1].npm) return w(Object.keys(c.v3).length);
      if (to === x.USDC) return w(c.usdc * 1000000n);
      if (to === TKN) return w(3n * 10n ** 18n);
      return w(0);
    }
    if (is("nextTokenId()")) return w(block < 500 ? 100 : block < HEAD ? 160 : NEXT);
    if (is("tokenOfOwnerByIndex(address,uint256)")) return w(Object.keys(c.v3)[Number(BigInt("0x" + a.slice(64)))]);
    if (is("ownerOf(uint256)")) {
      const p = (to === x.V4_PM ? c.v4 : c.v3)[id()];
      return p ? (block >= p.at ? addrWord(ME) : null) : to === x.V4_PM ? addrWord(OTHER) : null;
    }
    if (is("positions(uint256)")) { const p = c.v3[id()]; return block < p.at ? null : w(0, 0) + addrWord(TKN) + addrWord(x.USDC) + w(200, p.lo, p.hi, liq, 0, 0, 0, 0); }
    if (is("getPool(address,address,int24)")) return addrWord(POOL3);
    if (is("getPoolAndPositionInfo(uint256)")) { const p = c.v4[id()], u = t => BigInt.asUintN(24, BigInt(t)); return keyWords + w(u(p.lo) << 8n | u(p.hi) << 32n); }
    if (is("getPositionLiquidity(uint256)")) return w(c.liqAtMint && block < HEAD ? c.liqAtMint : liq);
    if (is("poolKeys(bytes25)")) { assert.equal("0x" + a.slice(0, 50), POOL4.slice(0, 52)); return keyWords; }
    if (is("getFeeGrowthInside(bytes32,int24,int24)")) return w(0, 5);                         // wrapped past zero
    if (is("getPositionInfo(bytes32,address,int24,int24,bytes32)")) return w(block < 500 ? 0 : liq, 0, (1n << 256n) - (2000000n << 128n) / liq);   // ≈ 2 USDC unclaimed
    throw new Error("unexpected call " + s + " to " + to);
  };
  c.fetch = async (url, o) => {
    const body = JSON.parse(o.body);
    if (!Array.isArray(body)) return c.one(url, body);
    if (body.length > (url === x.RPCS[0] ? 100 : 15)) return { json: async () => ({ message: "batch too big" }) };
    const out = [];
    for (const q of body) out.push({ id: q.id, ...await (await c.one(url, q)).json() });
    return { json: async () => out.reverse() };                 // answers may come in any order
  };
  c.one = async (url, { method, params }) => {
    const send = b => ({ json: async () => b });
    c.calls.push({ url, method, tx: params[0], tag: params[1] });
    if (c.down === true || (c.down && url === c.down)) throw new Error("HTTP 429");
    const past = c.past || [], upTo = b => past.filter(t => t.b <= (b === "latest" ? HEAD : Number(b)));
    if (method === "eth_blockNumber") return send({ result: "0x" + HEAD.toString(16) });
    if (method === "eth_getTransactionCount") return send({ result: "0x" + upTo(params[1]).filter(t => t.from === ME).length.toString(16) });
    if (method === "eth_getBalance") return send({ result: "0x" + upTo(params[1]).reduce((a, t) => a + (t.from === ME ? (t.eth || 0n) - 2000000n : 0n), 10n ** 18n).toString(16) });
    if (method === "eth_getTransactionReceipt") { const t = past.find(t => t.h === params[0]); return send({ result: { from: t.from, status: "0x1", transactionHash: t.h, gasUsed: "0x186a0", effectiveGasPrice: "0xa", l1Fee: "0xf4240", logs: t.logs } }); }
    if (method === "eth_getBlockByNumber") return send({ result: { transactions: past.filter(t => t.b === Number(params[0])).map(t => ({ from: t.from, hash: t.h })) } });
    if (method === "eth_getLogs") {
      const [{ fromBlock, toBlock, topics }] = params;
      assert.equal(fromBlock, toBlock);
      return send({ result: past.filter(t => t.b === Number(fromBlock)).flatMap(t => t.logs.map(l => ({ ...l, transactionHash: t.h }))).filter(l => topics.every((q, i) => q === null || q === l.topics[i])) });
    }
    assert.equal(method, "eth_call");                           // reads only, ever
    const { to, data, from } = params[0], block = params[1] === "latest" ? HEAD : Number(params[1]);
    if (!to) return send({ result: evm(data, id => id >= NEXT ? null : c.v4[id] ? ME.slice(2) : id % 3n ? OTHER : null) });
    if (to !== x.MULTICALL3) {
      assert.equal(data.slice(2, 10), sel("collect((uint256,address,uint128,uint128))")); assert.equal(from, ME);
      return c.broken.has("collect") ? send({ error: { message: "execution reverted" } }) : send({ result: "0x" + w(0, 1500000) });
    }
    const h = data.slice(10), at = b => Number(BigInt("0x" + h.slice(b * 2, b * 2 + 64))), base = at(32) + 32, out = [];
    for (let i = 0; i < at(32 + 32); i++) {
      const t = base + at(base + 32 * i), b = t + at(t + 32);
      out.push(read("0x" + h.slice(t * 2 + 24, t * 2 + 64), h.slice((b + 32) * 2, (b + 32 + at(b)) * 2), block));
    }
    let offs = "", pos = 32 * out.length, body = "";
    for (const r of out) { offs += word(pos); const d = r || "", enc = word(r === null ? 0 : 1) + word(64) + word(d.length / 2) + d.padEnd(Math.ceil(d.length / 64) * 64, "0"); body += enc; pos += enc.length / 2; }
    return send({ result: "0x" + word(32) + word(out.length) + offs + body });
  };
  return c;
}
const keychain = { ink_portfolio_wallet: ME };
const app = async (c, o = {}) => { const r = await runScript({ keychain, fetchImpl: c.fetch, ...o }); return { ...r, text: tableText(r.rec.tables[0]) }; };
const widget = async (c, family, o = {}) => { const r = await runScript({ keychain, fetchImpl: c.fetch, runsInWidget: true, widgetFamily: family, ...o }); return { ...r, html: widgetHtml(r.rec.widget, family) }; };
const loaded = async (c, o = {}) => { const r = await runScript({ fetchImpl: c.fetch, expose: ["load"], ...o }); return { ...r, d: await r.exposed.load(ME) }; };

// ------------------------------------------------ tests
await test("same addresses and maths as the terminal", () => {
  assert.deepEqual([x.V4_PM, x.V4_SV, x.MULTICALL3, x.USDT0, x.USDC, x.USDG, x.WETH].map(a => a.toLowerCase()), [L.V4_PM, L.V4_SV, L.MULTICALL3, L.USDT0, L.USDC, L.USDG, L.WETH].map(a => a.toLowerCase()));
  assert.deepEqual(Object.fromEntries(x.V3_DEXS.map(d => [d.factory, [d.key, d.npm, d.tier === "int24"]])), Object.fromEntries(Object.entries(L.V3_DEXS).map(([f, d]) => [f, [d.key, d.npm, d.slipstream]])));
  const lib = readFileSync(join(dirname(FILE), "../executor/lib.mjs"), "utf8");
  for (const p of [...x.ETH_POOLS, ...x.RPCS]) assert.ok(lib.includes(p), p);
  assert.equal(POOL4, L.v4PoolId({ currency0: KEY[0], currency1: KEY[1], fee: KEY[2], tickSpacing: KEY[3], hooks: KEY[4] }));
  for (const t of [-2000, -500, 0, 500, 2000]) assert.deepEqual(x.amountsOf(liq, t, -500, 500), L.amountsOf(liq, t, -500, 500));
  for (const [a, b] of [[TKN, x.USDC], [x.WETH, x.USDT0], [x.USDC, x.USDT0], ["0x" + "00".repeat(20), TKN]]) assert.equal(x.sideOf({ token0: a, token1: b }).quoteIs0, L.quoteSide(a, b));
  assert.equal(x.sideOf({ token0: TKN, token1: POOL3 }), null);
});

await test("cannot send anything and never takes a key", () => {
  assert.doesNotMatch(SRC, /sendRawTransaction|eth_sign|eth_sendTransaction/);
  assert.ok(x.validWallet(ME));
  assert.ok(!x.validWallet("0x" + "a".repeat(64)));             // that is a private key's length
});

await test("ETH price needs two pools that agree", async () => {
  close(x.ethFrom(202500, 202500), L.agreedPrice([1e12 / 1.0001 ** 202500, 1e12 / 1.0001 ** 202500]));
  assert.equal(x.ethFrom(202500, 203500), null);
  assert.equal(x.ethFrom(202500, null), null);
  await assert.rejects(loaded(chain({ ethTick2: 203500 })), /nggak cocok/);
});

await test("portfolio: value, fees, deposit at the open, PnL, net worth", async () => {
  const { d } = await loaded(chain());
  assert.deepEqual(d.rows.map(r => [r.id, r.posCount, r.symbol, r.quoteSymbol]).sort(), [["aero-v3:" + POOL3, 1, "TKN", "USDC"], ["v4:" + POOL4, 2, "TKN", "USDC"]]);
  const r = d.rows.find(r => r.posCount === 2), usdc = (lo, hi) => L.amountsOf(liq, T0, lo, hi)[1] / 1e6;
  close(r.depositUsd, usdc(T0 - 1000, T0 - 600) + usdc(T0 - 600, T0 - 200));      // all USDC when it was opened
  const [t0, u0] = L.amountsOf(liq, T0 - 700, T0 - 1000, T0 - 600), [t1] = L.amountsOf(liq, T0 - 700, T0 - 600, T0 - 200), px = 1.0001 ** (T0 - 700) * 1e12;
  close(r.valueUsd, u0 / 1e6 + (t0 + t1) / 1e18 * px);
  assert.ok(Math.abs(r.feesUsd - 4) < 1e-3, String(r.feesUsd));                   // 2 per NFT, fee growth wrapped
  close(r.pnlUsd, r.valueUsd + r.feesUsd - r.depositUsd);
  assert.ok(r.valueUsd < r.depositUsd);
  assert.equal(r.state, "in"); assert.equal(r.inRangeCount, 1);
  assert.ok(Math.abs(r.ageHours - 10) < 0.1);
  assert.equal(r.lpFeePct, 1);
  const a = d.rows.find(r => r.posCount === 1);
  assert.equal(a.feesUsd, 1.5); assert.equal(a.lpFeePct, 0.3); assert.ok(a.depositUsd > 0);
  assert.equal(d.stableUsd, 5);
  close(d.leftoverUsd, 3 * px);                                                   // 3 TKN lying in the wallet
  close(d.netWorthUsd, d.valueUsd + d.feesUsd + 5 + 0.1 * d.ethUsd + d.leftoverUsd);
  assert.deepEqual(d.warnings, []);
});

await test("second read reuses the found NFTs and deposits", async () => {
  const c = chain(), { docs, d } = await loaded(c);
  const scans = c.calls.filter(q => !q.tx.to).length;
  assert.equal(scans, 3);                                                         // 40,000 ids in three requests
  c.calls.length = 0;
  const again = await loaded(c, { docsDir: docs });
  assert.ok(c.calls.every(q => q.tx.to && q.tag === "latest"));
  close(again.d.pnlUsd, d.pnlUsd);
  delete c.v4[150]; c.v4[39999] = { lo: T0 - 1000, hi: T0 - 600, at: 90000 };     // one closed, a new one opened
  assert.deepEqual((await loaded(c, { docsDir: docs })).d.rows.find(r => r.id === "v4:" + POOL4).ids, ["151", "39999"]);
});

await test("unknown stays unknown", async () => {
  const c = chain(); c.broken.add("collect");
  const { d } = await loaded(c), a = d.rows.find(r => r.posCount === 1);
  assert.equal(a.feesUsd, null); assert.equal(a.pnlUsd, null); assert.equal(d.pnlUsd, null); assert.equal(d.feesUsd, null);
  assert.match(d.warnings.join(), /fee Aerodrome #77 nggak kebaca/);
  const up = (await loaded(chain({ liqAtMint: liq / 2n }))).d.rows.find(r => r.posCount === 2);
  assert.equal(up.depositUsd, null);                                              // liquidity was added later
  const part = (await loaded(chain({ liqAtMint: liq * 2n }))).d.rows.find(r => r.posCount === 2);
  assert.ok(part.depositUsd > 0);                                                 // partly closed: deposit of what is left
});

await test("a position that cannot be read is said out loud", async () => {
  const c = chain(); c.broken.add(x.V4_PM + ":" + sel("getPoolAndPositionInfo(uint256)") + ":" + word(150));
  const a = await app(c), w = await widget(c, "medium");
  assert.match(a.text, /Belum lengkap, total di atas bisa kurang: Uniswap v4 #150 nggak kebaca/);
  assert.match(w.html, /Belum lengkap/);
});

await test("one RPC down: the next one answers", async () => {
  const c = chain({ down: x.RPCS[0] }), { d } = await loaded(c);
  assert.equal(d.rows.length, 2);
  assert.ok(c.calls.some(q => q.url === x.RPCS[1]));
});

await test("all RPCs down: last numbers marked STALE, never as fresh", async () => {
  const c = chain(), ok = await widget(c, "large");
  assert.match(ok.html, /Updated/);
  c.down = true;
  for (const f of ["small", "medium", "large"]) assert.match((await widget(c, f, { docsDir: ok.docs })).html, /STALE/, f);
  const a = await app(c, { docsDir: ok.docs });
  assert.match(a.text, /STALE/); assert.match(a.text, /Gagal baca: HTTP 429/); assert.match(a.text, /TKN · USDC/);
  assert.match((await widget(c, "medium")).html, /Gagal: HTTP 429/);              // nothing saved yet
});

await test("range change: one notification per change", async () => {
  const c = chain(), one = await widget(c, "small");
  assert.equal(one.rec.notifications.length, 0);
  c.tick = T0 + 100;
  const two = await widget(c, "small", { docsDir: one.docs });
  assert.deepEqual(two.rec.notifications.map(q => q.title), ["Ink · TKN: di atas range", "Ink · TKN: di atas range"]);
  assert.equal((await widget(c, "small", { docsDir: one.docs })).rec.notifications.length, 0);
});

await test("app table, detail and every widget size", async () => {
  const c = chain(), a = await app(c);
  assert.match(a.text, /net worth/); assert.match(a.text, /TKN · USDC  ×2/); assert.doesNotMatch(a.text, /NaN|undefined|null|Infinity/);
  await a.rec.tables[0].snapshot.find(r => r.cells[0].title.includes("×2")).onSelect();
  assert.match(a.rec.alerts[0].message, /NFT #150, #151/); assert.doesNotMatch(a.rec.alerts[0].message, /NaN|undefined|null/);
  for (const f of ["small", "medium", "large", "extraLarge"]) { const h = (await widget(c, f)).html; assert.match(h, /NET WORTH/); assert.doesNotMatch(h, /NaN|undefined|null|Infinity/); }
  assert.match((await widget(chain({ v4: {}, v3: {} }), "medium")).html, /Nggak ada posisi LP terbuka/);
  assert.match((await widget(c, "medium", { keychain: {} })).html, /isi alamat wallet/);
});

// ------------------------------------------------ profit
const PM = "0x360e68faccca8ca495c1b759fd9eee466db9fb32", T = "0x" + x.keccakHex(Buffer.from("Transfer(address,address,uint256)").toString("hex")), MOD = "0x" + x.keccakHex(Buffer.from("ModifyLiquidity(bytes32,address,int24,int24,int256,bytes32)").toString("hex"));
const pad = a => "0x" + addrWord(a), sent = (token, from, to, v) => ({ address: token, topics: [T, pad(from), pad(to)], data: "0x" + word(v) });
const lp = (id, lo, hi, L) => ({ address: PM, topics: [MOD, POOL4, pad(x.V4_PM)], data: "0x" + word(lo) + word(hi) + word(L) + word(id) });
const usd = v => BigInt(v * 1e6), tkn = v => BigInt(v) * 10n ** 18n, NFT = [150, T0 - 1000, T0 - 600];
const story = () => [
  { b: 499, from: ME, logs: [] },                                                                           // approve
  { b: 500, from: ME, logs: [sent(x.USDC, ME, PM, usd(1000)), lp(...NFT, liq)] },                           // open
  { b: 600, from: ME, logs: [sent(x.USDC, PM, ME, usd(600)), sent(TKN, PM, ME, tkn(420)), lp(...NFT, -liq)] },   // close
  { b: 610, from: "0x" + OTHER, logs: [sent(x.USDC, "0x" + OTHER, ME, usd(5000))] },                        // money sent in: not profit
  { b: 610, from: ME, logs: [sent(TKN, ME, PM, tkn(420)), sent(x.USDC, PM, ME, usd(450))] },                // sell the token
  { b: 700, from: ME, eth: -(10n ** 17n), logs: [] },                                                       // ETH sent away: not a loss
].map((t, i) => ({ ...t, h: "0x" + word(i + 1) }));
const history = async (c, o = {}) => { const r = await runScript({ fetchImpl: c.fetch, expose: ["syncProfit", "analyse", "load", "showProfit"], ...o }); return { ...r, p: await r.exposed.syncProfit(ME) }; };
const empty = { rows: [], warnings: [], leftBy: {} };

await test("profit: open, close and sale become one trade, transfers in and out do not count", async () => {
  const c = chain({ past: story(), v4: {}, v3: {} }), { p, docs } = await history(c), a = x.analyse(p, empty, 0);
  assert.equal(p.nonce, 5); assert.equal(p.txs.length, 3); assert.equal(p.skipped, 0);
  assert.equal(a.closed.length, 1); assert.equal(a.open.length, 0);
  const t = a.closed[0], gas = 3 * 2e6 / 1e18 * x.ethFrom(202500, 202500);
  close(t.cash, 50 - gas); close(t.gas, gas); close(t.spent, 1000, 1e-6); assert.equal(t.name, "TKN");
  assert.ok(Math.abs(t.fee - 2) < 1e-3, String(t.fee));                                                     // owed one block before the close
  close(a.fee + a.other - a.gas, a.real);                                                                   // the parts add up
  assert.deepEqual([a.wins, a.losses, a.even], [1, 0, 0]);
  // nothing new: no history is read again
  c.calls.length = 0;
  assert.equal((await history(c, { docsDir: docs })).p.txs.length, 3);
  assert.ok(c.calls.every(q => q.method === "eth_blockNumber" || q.method === "eth_getTransactionCount"));
});

await test("profit: the second RPC takes over in small batches", async () => {
  const { p } = await history(chain({ past: story(), v4: {}, v3: {}, down: x.RPCS[0] }));
  assert.equal(p.txs.length, 3);
  await assert.rejects(history(chain({ past: story(), down: true })), /429/);
});

const HOUR = 3.6e6, base = { nft: {}, meta: { [TKN]: { symbol: "TKN", decimals: 18 } }, skipped: 0 };
const tx = (h, cash, tok, liq = {}, over = {}) => ({ h: "0x" + h, b: h, t: Date.now() - 48 * HOUR + h * HOUR, coin: TKN, cash, gas: 0, fee: 0, tok, px: 1, liq, ...over });
await test("profit: re-entry makes a new trade, a late sale counts for the old one", () => {
  const p = { ...base, txs: [tx(1, -100, 0, { "v4:1": "5" }), tx(2, 70, 40, { "v4:1": "-5" }), tx(3, 39.5, -39.5), tx(4, 0.5, -0.5), tx(5, -100, 0, { "v4:2": "5" })] };
  const a = x.analyse(p, { ...empty, rows: [{ coin: TKN, symbol: "TKN", valueUsd: 90, feesUsd: 4 }] }, 0);
  assert.equal(a.closed.length, 1); close(a.closed[0].cash, 10); assert.equal(a.closed[0].to, p.txs[2].t);
  close(a.open[0].profit, -6); close(a.openPnl, -6); assert.deepEqual(a.foreign, []);
});

await test("profit: closed but the token is not sold yet is still running", () => {
  const p = { ...base, txs: [tx(1, -100, 0, { "v4:1": "5" }), tx(2, 60, 40, { "v4:1": "-5" })] };
  const a = x.analyse(p, { ...empty, leftBy: { [TKN]: 30 } }, 0);
  assert.equal(a.closed.length, 0); close(a.open[0].profit, -10); assert.equal(a.left, 0);
  assert.equal(x.analyse(p, empty, 0).openPnl, null);                                                       // its price is unknown: no number
  assert.equal(x.analyse(p, { ...empty, leftBy: { [TKN]: 30 }, warnings: ["x"] }, 0).openPnl, null);
});

await test("profit: break-even is no loss, periods count by closing day", () => {
  const pair = (h, out) => [tx(h, -100, 0, { ["v4:" + h]: "5" }), tx(h + 1, out, 0, { ["v4:" + h]: "-5" })];
  const p = { ...base, txs: [...pair(1, 110), ...pair(3, 100), ...pair(5, 95)] }, a = x.analyse(p, empty, 7);
  assert.deepEqual([a.wins, a.losses, a.even], [1, 1, 1]); close(a.real, 5); close(a.avgLoss, -5);
  assert.equal(a.days.reduce((s, d) => s + d.n, 0), 3);
  p.txs.forEach(t => { t.t -= 10 * 24 * HOUR; });
  assert.equal(x.analyse(p, empty, 7).closed.length, 0); assert.equal(x.analyse(p, empty, 30).closed.length, 3);
  assert.deepEqual(x.analyse(p, { ...empty, rows: [{ coin: "0xother", symbol: "ZZZ", valueUsd: 1, feesUsd: 0 }] }, 0).foreign, ["ZZZ"]);
});

await test("profit screen, and seven days in the large widget", async () => {
  const c = chain({ past: story(), v4: {}, v3: {} }), r = await runScript({ fetchImpl: c.fetch, expose: ["load", "showProfit"] });
  assert.doesNotMatch((await widget(c, "large", { docsDir: r.docs })).html, /PROFIT JADI/);                 // not built yet
  await r.exposed.showProfit(ME, await r.exposed.load(ME));
  const rows = r.rec.tables[0].snapshot, text = tableText(r.rec.tables[0]);
  for (const q of [/\$\+50\.00/, /100%/, /PER HARI/, /PER KOIN/, /RIWAYAT · 1 TRADE/]) assert.match(text, q);
  assert.doesNotMatch(text, /NaN|undefined|null|Infinity|-0\.00/);
  await rows.find(q => q.onSelect).onSelect();
  assert.match(r.rec.alerts[0].message, /modal \$1,000\.00/);
  const w = await widget(c, "large", { docsDir: r.docs });
  assert.match(w.html, /PROFIT JADI · 7 HARI/); assert.match(w.html, /\+50\.0/); assert.doesNotMatch(w.html, /NaN|undefined/);
  c.down = true;
  assert.match((await widget(c, "large", { docsDir: r.docs })).html, /STALE[\s\S]*PROFIT JADI/);
});

console.log(`\n${n} tests OK`);

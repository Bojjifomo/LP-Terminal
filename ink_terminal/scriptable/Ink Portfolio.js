// Variables used by Scriptable.
// These must be at the very top of the file. Do not edit.
// icon-color: purple; icon-glyph: briefcase;
// ============================================================================
//  Ink Portfolio : posisi LP wallet lu di Ink (chain 57073) : BACA DOANG
//
//  Cuma butuh ALAMAT wallet (0x…), bukan private key. Nggak bisa kirim
//  transaksi: close / claim / re-entry / flip tetap dari LP Terminal di Mac.
//
//  Satu baris per pool, sama dengan tab Portfolio Ink di terminal:
//   - Uniswap v4 + v3, Aerodrome Slipstream, Velodrome Slipstream.
//   - Deposit = isi posisi di block waktu dibuka, dibaca dari chain.
//     PnL = nilai + fee belum claim − deposit. Fee yang udah di-claim nggak ikut.
//   - Kalau RPC Ink mati: angka terakhir tetap tampil, ditandain STALE.
//
//  PASANG:
//   1. Scriptable: + > tempel file ini > kasih nama "Ink Portfolio".
//   2. Jalanin sekali di app: isi alamat wallet (disimpan di Keychain HP).
//   3. Home Screen > widget Scriptable (small / medium / large) > Script:
//      Ink Portfolio. Parameter boleh kosong, atau alamat wallet lain.
// ============================================================================

if (config.runsInWidget) {   // fallback kalau script crash sebelum widget asli jadi
  try {
    const _f = new ListWidget();
    _f.backgroundColor = new Color("#11131A");
    const _t = _f.addText("Ink Portfolio: script crash sebelum widget jadi. Tap buat buka di app.");
    _t.font = Font.systemFont(11); _t.textColor = new Color("#FF453A");
    _f.url = "scriptable:///run/" + encodeURIComponent(Script.name());
    Script.setWidget(_f);
  } catch (e) { }
}

// ============================== SETTINGS ====================================
const VERSION = "1.0 (Des 2026)";
const SETTINGS = {
  NOTIFY_RANGE: true,     // notifikasi kalau posisi keluar / masuk range
  ALERT_PNL_PCT: -10,     // tanda merah kalau PnL ≤ ini (null = mati)
};
const KEYCHAIN_WALLET = "ink_portfolio_wallet";

// Same addresses as ink_terminal/executor/lib.mjs (checked by tests/test_scriptable.mjs).
const RPCS = ["https://rpc-gel.inkonchain.com", "https://rpc-qnd.inkonchain.com", "https://ink.drpc.org"];
const ZERO = "0x0000000000000000000000000000000000000000", WETH = "0x4200000000000000000000000000000000000006";
const USDT0 = "0x0200c29006150606b650577bbe7b6248f58470c1", USDC = "0x2d270e6886d130d724215a266106e6832161eaed", USDG = "0xe343167631d89b6ffc58b88d6b7fb0228795491d";
const MULTICALL3 = "0xca11bde05977b3631167028862be2a173976ca11";
const V4_PM = "0x1b35d13a2e2528f192637f14b05f0dc0e7deb566", V4_SV = "0x76fd297e2d437cd7f76d50f01afe6160f86e9990";
const V3_DEXS = [
  { key: "uni-v3", name: "Uniswap v3", factory: "0x640887a9ba3a9c53ed27d0f7e8246a4f933f3424", npm: "0xc0836e5b058bbe22ae2266e1ac488a1a0fd8dce8", tier: "uint24" },
  { key: "aero-v3", name: "Aerodrome", factory: "0x7660bf2adefc687c22906112ca323d60a00358cf", npm: "0x4857db576ee0e45f10525ec59527bfd10beec60b", tier: "int24" },
  { key: "velo-v3", name: "Velodrome", factory: "0x04625b046c69577efc40e6c0bb83cdbafab5a55f", npm: "0x991d5546c4b442b4c5fdc4c8b8b8d131deb24702", tier: "int24" },
];
const V4 = { key: "v4", name: "Uniswap v4", npm: V4_PM };
const ETH_POOLS = ["0x63469b9532e95c3a269d3070a31cf9f5c23204e7", "0xbeb76cc0b8368dc0e4968de92ee0386f2135463f4ab0737edd7c88b9c58430c6"];
const QUOTE_RANK = { [USDT0]: 5, [USDC]: 4, [USDG]: 3, [WETH]: 2, [ZERO]: 1 };
const KNOWN = { [USDT0]: { symbol: "USDT0", decimals: 6 }, [USDC]: { symbol: "USDC", decimals: 6 }, [USDG]: { symbol: "USDG", decimals: 6 }, [WETH]: { symbol: "WETH", decimals: 18 }, [ZERO]: { symbol: "ETH", decimals: 18 } };
const MAX_NFTS = 200;

// ----------------------------- keccak-256 -----------------------------------
const KECCAK_RC = [
  0x0000000000000001n, 0x0000000000008082n, 0x800000000000808An, 0x8000000080008000n,
  0x000000000000808Bn, 0x0000000080000001n, 0x8000000080008081n, 0x8000000000008009n,
  0x000000000000008An, 0x0000000000000088n, 0x0000000080008009n, 0x000000008000000An,
  0x000000008000808Bn, 0x800000000000008Bn, 0x8000000000008089n, 0x8000000000008003n,
  0x8000000000008002n, 0x8000000000000080n, 0x000000000000800An, 0x800000008000000An,
  0x8000000080008081n, 0x8000000000008080n, 0x0000000080000001n, 0x8000000080008008n,
];
const KECCAK_RHO = [1, 3, 6, 10, 15, 21, 28, 36, 45, 55, 2, 14, 27, 41, 56, 8, 25, 43, 62, 18, 39, 61, 20, 44];
const KECCAK_PI = [10, 7, 11, 17, 18, 3, 5, 16, 8, 21, 24, 4, 15, 23, 19, 13, 12, 2, 20, 14, 22, 9, 6, 1];
const M64 = (1n << 64n) - 1n;
const rotl64 = (x, n) => ((x << n) | (x >> (64n - n))) & M64;

// bytes: array of numbers 0-255. Returns lowercase hex without 0x.
function keccakBytes(bytes) {
  bytes = bytes.slice();
  const rate = 136, pad = rate - (bytes.length % rate);
  if (pad === 1) bytes.push(0x81);
  else { bytes.push(0x01); for (let i = 1; i < pad - 1; i++) bytes.push(0); bytes.push(0x80); }
  const s = new Array(25).fill(0n);
  for (let off = 0; off < bytes.length; off += rate) {
    for (let i = 0; i < 17; i++) {
      let lane = 0n;
      for (let b = 0; b < 8; b++) lane |= BigInt(bytes[off + i * 8 + b]) << BigInt(b * 8);
      s[i] ^= lane;
    }
    for (let round = 0; round < 24; round++) {
      const C = [0, 1, 2, 3, 4].map(x => s[x] ^ s[x + 5] ^ s[x + 10] ^ s[x + 15] ^ s[x + 20]);
      for (let x = 0; x < 5; x++) {
        const D = C[(x + 4) % 5] ^ rotl64(C[(x + 1) % 5], 1n);
        for (let y = 0; y < 25; y += 5) s[x + y] = (s[x + y] ^ D) & M64;
      }
      let cur = s[1];
      for (let t = 0; t < 24; t++) { const j = KECCAK_PI[t], tmp = s[j]; s[j] = rotl64(cur, BigInt(KECCAK_RHO[t])); cur = tmp; }
      for (let y = 0; y < 25; y += 5) {
        const a = s.slice(y, y + 5);
        for (let x = 0; x < 5; x++) s[y + x] = (a[x] ^ ((~a[(x + 1) % 5] & M64) & a[(x + 2) % 5])) & M64;
      }
      s[0] = (s[0] ^ KECCAK_RC[round]) & M64;
    }
  }
  let out = "";
  for (let i = 0; i < 4; i++) { let lane = s[i]; for (let b = 0; b < 8; b++) { out += Number(lane & 0xFFn).toString(16).padStart(2, "0"); lane >>= 8n; } }
  return out;
}
const hexBytes = h => { const s = h.replace(/^0x/, ""); const o = []; for (let i = 0; i < s.length; i += 2) o.push(parseInt(s.substr(i, 2), 16)); return o; };
const keccakHex = h => keccakBytes(hexBytes(h));
const keccakText = t => keccakBytes(Array.from(unescape(encodeURIComponent(t)), c => c.charCodeAt(0)));
const SEL_CACHE = {};
const sel = sig => SEL_CACHE[sig] || (SEL_CACHE[sig] = keccakText(sig).slice(0, 8));

// ----------------------------- ABI helpers ----------------------------------
const TWO256 = 1n << 256n;
const word = v => { let b = BigInt(v); if (b < 0n) b += TWO256; return b.toString(16).padStart(64, "0"); };
const addrWord = a => a.toLowerCase().replace(/^0x/, "").padStart(64, "0");
const words = h => { const s = String(h || "").replace(/^0x/, ""); const o = []; for (let i = 0; i + 64 <= s.length; i += 64) o.push(s.slice(i, i + 64)); return o; };
const uint = w => BigInt("0x" + (w || "0"));
const int = (w, bits = 256) => {   // two's complement of the low `bits` bits
  const m = (1n << BigInt(bits)) - 1n, v = uint(w) & m;
  return v >= (1n << BigInt(bits - 1)) ? v - (1n << BigInt(bits)) : v;
};
const wordAddr = w => "0x" + String(w).slice(24).toLowerCase();
const num = b => Number(b);

function decodeString(h) {
  if (!h) return null;
  const w = words(h);
  try {
    if (w.length >= 3) {
      const len = num(uint(w[1]));
      const hex = h.replace(/^0x/, "").slice(128, 128 + len * 2);
      return decodeURIComponent(escape(String.fromCharCode(...hexBytes(hex)))).replace(/[\u0000-\u001f]/g, "").trim();
    }
    if (w.length === 1) return String.fromCharCode(...hexBytes(w[0]).filter(c => c > 31)).trim();   // bytes32 symbols
  } catch (e) { }
  return null;
}

// ----------------------------- RPC ------------------------------------------
let RPC_CALLS = 0, rpcAt = 0;
// The node answered and the call itself is what failed: another node would say the same.
const isRevert = m => /revert|out of gas|invalid opcode/i.test(m);
async function rpc(method, params) {
  let last;
  for (let i = 0; i < RPCS.length * (config.runsInWidget ? 1 : 2); i++) {
    const at = rpcAt;
    try {
      RPC_CALLS++;
      const req = new Request(RPCS[at]);
      req.timeoutInterval = config.runsInWidget ? 8 : 15;
      req.headers = { "Accept": "application/json", "Content-Type": "application/json" };
      req.method = "POST";
      req.body = JSON.stringify({ jsonrpc: "2.0", id: 1, method, params });
      const j = await req.loadJSON();
      if (j && j.result !== undefined && j.result !== null) return j.result;
      last = new Error((j && j.error && j.error.message) || "RPC Ink nggak ngasih jawaban");
    } catch (e) { last = e; }
    if (isRevert(String(last.message))) throw last;
    if (rpcAt === at) rpcAt = (at + 1) % RPCS.length;   // parallel calls move on together, not past each other
  }
  throw last;
}
const tagOf = block => block === undefined ? "latest" : "0x" + Number(block).toString(16);

// Multicall3.tryAggregate(false, (address,bytes)[]) → [returndata hex | null]
async function multicall(calls, block, chunk = 120) {
  const parts = [];
  for (let i = 0; i < calls.length; i += chunk) parts.push(calls.slice(i, i + chunk));
  const out = await Promise.all(parts.map(async part => {
    const bodies = part.map(([to, data]) => {
      const len = data.length / 2;
      return addrWord(to) + word(64) + word(len) + data.padEnd(Math.ceil(len / 32) * 64, "0");
    });
    let offs = "", pos = 32 * part.length;
    for (const b of bodies) { offs += word(pos); pos += b.length / 2; }
    const data = "0x" + sel("tryAggregate(bool,(address,bytes)[])") + word(0) + word(64) + word(part.length) + offs + bodies.join("");
    const h = (await rpc("eth_call", [{ to: MULTICALL3, data }, tagOf(block)])).slice(2);
    const at = byte => num(uint(h.slice(byte * 2, byte * 2 + 64)));
    const arr = at(0), got = [];
    if (at(arr) !== part.length) throw new Error("Jawaban RPC Ink nggak lengkap");
    for (let k = 0; k < part.length; k++) {
      const t = arr + 32 + at(arr + 32 + 32 * k), b = t + at(t + 32), len = at(b);
      got.push(at(t) && len ? h.slice((b + 32) * 2, (b + 32 + len) * 2) : null);   // no code at that address: also null
    }
    return got;
  }));
  return [].concat(...out);
}
const call = (to, sig, ...args) => [to, sel(sig) + args.join("")];
const first = h => h ? uint(words(h)[0]) : null;

async function inBatches(list, size, fn) {
  for (let i = 0; i < list.length; i += size) await Promise.all(list.slice(i, i + size).map(fn));
}

// ----------------------------- math -----------------------------------------
const mod256 = x => ((x % TWO256) + TWO256) % TWO256;
const sqrtAt = t => Math.pow(1.0001, t / 2);
function amountsOf(L, tick, lo, hi) {   // raw (token0, token1), as lib.mjs
  const l = Number(L), sa = sqrtAt(lo), sb = sqrtAt(hi), sp = sqrtAt(tick);
  if (l <= 0) return [0, 0];
  if (tick < lo) return [l * (1 / sa - 1 / sb), 0];
  if (tick >= hi) return [0, l * (sb - sa)];
  return [l * (1 / sp - 1 / sb), l * (sp - sa)];
}
// ETH price from two pools that must agree. No fallback number: a wrong price is worse than none.
function ethFrom(tickA, tickB) {
  const p = [tickA, tickB].map(t => t === null ? NaN : 1e12 / Math.pow(1.0001, t));
  if (!p.every(x => x > 10 && x < 1e6) || Math.max(...p) / Math.min(...p) > 1.03) return null;
  return (p[0] + p[1]) / 2;
}
const slotCall = pool => pool.length === 66 ? call(V4_SV, "getSlot0(bytes32)", pool.slice(2)) : call(pool, "slot0()");
const tickOf = h => h ? num(int(words(h)[1], 24)) : null;
// Which token is the money side. null: neither, so no dollar value.
function sideOf(k) {
  const a = QUOTE_RANK[k.token0] || 0, b = QUOTE_RANK[k.token1] || 0;
  if (!a && !b) return null;
  return a > b ? { quoteIs0: true, quote: k.token0, base: k.token1 } : { quoteIs0: false, quote: k.token1, base: k.token0 };
}
function pricer(k, meta, eth) {   // tick → USD per base token
  const s = sideOf(k), d0 = meta[k.token0].decimals, d1 = meta[k.token1].decimals;
  const qUsd = QUOTE_RANK[s.quote] >= 3 ? 1 : eth;
  const px = t => { const p = Math.pow(1.0001, t) * 10 ** (d0 - d1); return (s.quoteIs0 ? 1 / p : p) * qUsd; };
  const usd = (a0, a1, t) => {
    const b = Number(s.quoteIs0 ? a1 : a0) / 10 ** (s.quoteIs0 ? d1 : d0), q = Number(s.quoteIs0 ? a0 : a1) / 10 ** (s.quoteIs0 ? d0 : d1);
    return b * px(t) + q * qUsd;
  };
  return { ...s, px, usd };
}

// ----------------------------- which NFTs -----------------------------------
// The Uniswap v4 NFT has no per-wallet list and Ink's free RPCs refuse wide log searches.
// So one eth_call runs this small loop on the node: ownerOf(lo..hi), return the ids that are
// ours. It is never deployed or sent. 16,000 ids per ~300-byte request.
const SCAN = 16000;
function ownerScanCode(lo, hi, wallet) {
  const p4 = n => "63" + n.toString(16).padStart(8, "0"), p1 = n => "60" + n.toString(16).padStart(2, "0"), p20 = a => "73" + a.slice(2);
  const head = "7f" + sel("ownerOf(uint256)").padEnd(64, "0") + "600052" + "6080" + p4(lo);   // stack: out pointer, id
  const loop = head.length / 2;
  const ask = "5b" + "80600452" + "6000604052" + "6020604060246000" + p20(V4_PM) + "5afa50" + "604051" + p20(wallet) + "1415";
  const keep = "808252" + "9060200190";                                                       // *pointer = id; pointer += 32
  const next = loop + ask.length / 2 + 3 + keep.length / 2;
  return "0x" + head + ask + p1(next) + "57" + keep + "5b600101" + "80" + p4(hi) + "1015" + p1(loop) + "57" + "50" + "60809003" + "6080f3";
}
async function scanOwned(lo, hi, wallet) {
  try { return words(await rpc("eth_call", [{ data: ownerScanCode(lo, hi, wallet) }, "latest"])).map(w => uint(w).toString()); }
  catch (e) {
    if (hi - lo < 1000 || !isRevert(String(e.message))) throw e;
    const mid = Math.floor((lo + hi) / 2);   // the node's gas cap: halve
    return (await scanOwned(lo, mid, wallet)).concat(await scanOwned(mid + 1, hi, wallet));
  }
}
async function v4Ids(wallet, want, next, known) {
  const found = new Set();
  if (!want) return [];
  const me = addrWord(wallet);
  if (known.length) (await multicall(known.map(id => call(V4_PM, "ownerOf(uint256)", word(id))))).forEach((h, i) => { if (h && words(h)[0] === me) found.add(known[i]); });
  for (let hi = next - 1; hi > 0 && found.size < want;) {
    const jobs = [];
    for (let j = 0; j < 3 && hi > 0; j++) { const lo = Math.max(1, hi - SCAN + 1); jobs.push(scanOwned(lo, hi, wallet)); hi = lo - 1; }
    for (const ids of await Promise.all(jobs)) ids.forEach(id => found.add(id));
  }
  return [...found];
}

// ----------------------------- positions ------------------------------------
async function readPositions(wallet, owned, s, warn) {
  const out = [], jobs = [];
  for (const [i, dex] of V3_DEXS.entries()) {
    const n = owned.v3[i];
    if (n > MAX_NFTS) warn(`${dex.name}: cuma ${MAX_NFTS} dari ${n} NFT yang dibaca`);
    for (let k = Math.max(0, n - MAX_NFTS); k < n; k++) jobs.push({ dex, k });
  }
  if (jobs.length) {
    const ids = await multicall(jobs.map(j => call(j.dex.npm, "tokenOfOwnerByIndex(address,uint256)", addrWord(wallet), word(j.k))));
    const got = jobs.map((j, i) => ({ dex: j.dex, id: ids[i] ? first(ids[i]).toString() : null })).filter(p => p.id || warn(`${p.dex.name}: 1 NFT nggak kebaca`));
    const pos = await multicall(got.map(p => call(p.dex.npm, "positions(uint256)", word(p.id))));
    const live = [];
    got.forEach((p, i) => {
      if (!pos[i]) return warn(`${p.dex.name} #${p.id} nggak kebaca`);
      const w = words(pos[i]), L = uint(w[7]);
      if (!L && !uint(w[10]) && !uint(w[11])) return;   // closed, only the empty NFT is left
      live.push({ ...p, token0: wordAddr(w[2]), token1: wordAddr(w[3]), tier: w[4], lo: num(int(w[5], 24)), hi: num(int(w[6], 24)), L });
    });
    const pools = await multicall(live.map(p => call(p.dex.factory, `getPool(address,address,${p.dex.tier})`, addrWord(p.token0), addrWord(p.token1), p.tier)));
    live.forEach((p, i) => { if (pools[i]) out.push({ ...p, pool: wordAddr(words(pools[i])[0]) }); else warn(`${p.dex.name} #${p.id}: pool nggak kebaca`); });
  }
  const ids = await v4Ids(wallet, owned.v4, owned.v4Next, s.v4 || []);
  if (ids.length < owned.v4) warn(`Uniswap v4: baru ketemu ${ids.length} dari ${owned.v4} NFT`);
  s.v4 = ids;
  const r = await multicall(ids.flatMap(id => [call(V4_PM, "getPoolAndPositionInfo(uint256)", word(id)), call(V4_PM, "getPositionLiquidity(uint256)", word(id))]));
  ids.forEach((id, i) => {
    const info = r[2 * i], liq = r[2 * i + 1];
    if (!info || !liq) return warn(`Uniswap v4 #${id} nggak kebaca`);
    const w = words(info), L = first(liq);
    if (!L) return;
    out.push({ dex: V4, id, token0: wordAddr(w[0]), token1: wordAddr(w[1]), pool: "0x" + keccakHex(w.slice(0, 5).join("")),
      lo: num(int((uint(w[5]) >> 8n).toString(16), 24)), hi: num(int((uint(w[5]) >> 32n).toString(16), 24)), L });
  });
  return out;
}

async function readFees(wallet, positions, warn) {
  const v4 = positions.filter(p => p.dex === V4), Q128 = 1n << 128n;
  const r = await multicall(v4.flatMap(p => {
    const at = [word(p.lo), word(p.hi)];
    return [call(V4_SV, "getFeeGrowthInside(bytes32,int24,int24)", p.pool.slice(2), ...at), call(V4_SV, "getPositionInfo(bytes32,address,int24,int24,bytes32)", p.pool.slice(2), addrWord(V4_PM), ...at, word(p.id))];
  }));
  v4.forEach((p, i) => {
    if (!r[2 * i] || !r[2 * i + 1]) return warn(`fee Uniswap v4 #${p.id} nggak kebaca`);
    const g = words(r[2 * i]).map(uint), last = words(r[2 * i + 1]).map(uint);
    p.fees = [mod256(g[0] - last[1]) * p.L / Q128, mod256(g[1] - last[2]) * p.L / Q128];
  });
  // v3: what collect() would pay, asked with eth_call. Nothing is sent.
  const max = word(Q128 - 1n);
  await inBatches(positions.filter(p => p.dex !== V4), 6, async p => {
    try {
      const data = "0x" + sel("collect((uint256,address,uint128,uint128))") + word(p.id) + addrWord(wallet) + max + max;
      p.fees = words(await rpc("eth_call", [{ from: wallet, to: p.dex.npm, data }, "latest"])).slice(0, 2).map(uint);
      if (p.fees.length < 2) throw new Error("kosong");
    } catch (e) { p.fees = undefined; warn(`fee ${p.dex.name} #${p.id} nggak kebaca`); }
  });
}

async function readTokens(addrs, cache) {
  for (const a of Object.keys(KNOWN)) cache[a] = KNOWN[a];
  const need = [...new Set(addrs)].filter(a => !cache[a]);
  const r = await multicall(need.flatMap(a => [call(a, "symbol()"), call(a, "decimals()")]));
  // Guessed decimals would show a wrong value: such a token stays unknown.
  need.forEach((a, i) => { if (r[2 * i + 1]) cache[a] = { symbol: (decodeString(r[2 * i]) || a.slice(2, 8)).slice(0, 24), decimals: num(first(r[2 * i + 1])) }; });
}

// ----------------------------- deposit from the chain -------------------------
// The free RPCs answer eth_call for old blocks. So: find the block the NFT was minted in, then
// value what the position held there. Kept on the phone, so each NFT is looked up once.
const existsCall = p => p.dex === V4 ? call(V4_PM, "nextTokenId()") : call(p.dex.npm, "ownerOf(uint256)", word(p.id));
const exists = (p, h) => p.dex === V4 ? h !== null && first(h) > BigInt(p.id) : h !== null;
async function readHistory(positions, s, head, until) {
  s.born = s.born || {};
  const keyOf = p => p.dex.key + ":" + p.id;
  let todo = positions.filter(p => !s.born[keyOf(p)] && p.L > 0n);
  while (todo.length && Date.now() < until) {
    const p = todo[0];
    let lo = 0, hi = head;   // not there at lo, there at hi
    while (hi - lo > 1 && Date.now() < until) {
      const at = [...new Set([1, 2, 3, 4].map(i => lo + Math.floor((hi - lo) * i / 5)))].filter(b => b > lo && b < hi);
      const there = await Promise.all(at.map(async b => exists(p, (await multicall([existsCall(p)], b))[0])));
      const k = there.indexOf(true);
      if (k < 0) lo = at[at.length - 1]; else { hi = at[k]; if (k > 0) lo = at[k - 1]; }
    }
    if (hi - lo > 1) return;
    // Everything minted in the same block (one ladder) is settled together.
    const calls = todo.map(existsCall), [before, after] = await Promise.all([multicall(calls, hi - 1), multicall(calls, hi)]);
    const same = todo.filter((q, i) => q === p || (!exists(q, before[i]) && exists(q, after[i])));
    const r = await multicall([slotCall(ETH_POOLS[0]), slotCall(ETH_POOLS[1]), call(MULTICALL3, "getCurrentBlockTimestamp()"),
      ...same.flatMap(q => [slotCall(q.pool), q.dex === V4 ? call(V4_PM, "getPositionLiquidity(uint256)", word(q.id)) : call(q.dex.npm, "positions(uint256)", word(q.id))])], hi);
    const eth = ethFrom(tickOf(r[0]), tickOf(r[1]));
    same.forEach((q, i) => {
      const liq = r[4 + 2 * i];
      s.born[keyOf(q)] = { at: num(first(r[2])) * 1000, eth, tick: tickOf(r[3 + 2 * i]), L: liq ? uint(words(liq)[q.dex === V4 ? 0 : 7]).toString() : null };
    });
    todo = todo.filter(q => !same.includes(q));
  }
}
function depositOf(p, born, meta) {
  if (!born || born.tick === null || born.L === null || p.L <= 0n || p.L > BigInt(born.L)) return null;   // topped up later: unknown
  const pr = pricer(p, meta, born.eth);
  const v = pr.usd(...amountsOf(p.L, born.tick, p.lo, p.hi), born.tick);
  return isFinite(v) && v > 0 ? v : null;
}

// ----------------------------- portfolio --------------------------------------
async function load(wallet, onEarly) {
  const started = Date.now(), file = fileOf(wallet), s = file.read({ v: 1 }), me = addrWord(wallet);
  s.meta = s.meta || {}; s.held = s.held || {};
  const warnings = [], warn = t => { warnings.push(t); };
  const bal = a => call(a, "balanceOf(address)", me);
  const top = await multicall([call(MULTICALL3, "getEthBalance(address)", me), bal(WETH), bal(USDT0), bal(USDC), bal(USDG), slotCall(ETH_POOLS[0]), slotCall(ETH_POOLS[1]),
    call(MULTICALL3, "getBlockNumber()"), bal(V4_PM), call(V4_PM, "nextTokenId()"), ...V3_DEXS.map(d => bal(d.npm))]);
  if (top.some(x => x === null)) throw new Error("Saldo wallet di Ink belum kebaca");
  const v = top.map(first), eth = ethFrom(tickOf(top[5]), tickOf(top[6]));
  if (!eth) throw new Error("Harga ETH dari dua pool nggak cocok");
  const balances = { eth: Number(v[0]) / 1e18, weth: Number(v[1]) / 1e18, usdt0: Number(v[2]) / 1e6, usdc: Number(v[3]) / 1e6, usdg: Number(v[4]) / 1e6 };
  const positions = await readPositions(wallet, { v4: num(v[8]), v4Next: num(v[9]), v3: v.slice(10).map(num) }, s, warn);

  await Promise.all([readFees(wallet, positions, warn), readTokens(positions.flatMap(p => [p.token0, p.token1]), s.meta)]);
  const good = positions.filter(p => {
    if (!sideOf(p)) return void warn(`${p.dex.name} #${p.id}: nggak ada sisi USD/ETH, nggak bisa dinilai`);
    if (!s.meta[p.token0] || !s.meta[p.token1]) return void warn(`${p.dex.name} #${p.id}: desimal token nggak kebaca`);
    return true;
  });
  // Tokens a position ever held stay in the list, so what is left in the wallet after a close counts too.
  for (const p of good) { const b = sideOf(p).base; if (!QUOTE_RANK[b]) s.held[b] = { pool: p.pool, token0: p.token0, token1: p.token1, t: started }; }
  s.held = Object.fromEntries(Object.entries(s.held).sort((a, b) => b[1].t - a[1].t).slice(0, 60));
  const pools = [...new Set(good.map(p => p.pool))], left = Object.keys(s.held), bases = [...new Set(good.map(p => sideOf(p).base))].filter(a => a !== ZERO && a !== WETH);
  const feePools = pools.filter(p => p.length === 42);
  const r = await multicall([...pools.map(slotCall), ...bases.map(a => call(a, "totalSupply()")), ...feePools.map(p => call(p, "fee()")), ...left.flatMap(a => [bal(a), slotCall(s.held[a].pool)])]);
  const slot = Object.fromEntries(pools.map((p, i) => [p, r[i]])), supply = Object.fromEntries(bases.map((a, i) => [a, first(r[pools.length + i])]));
  const at = pools.length + bases.length, fee = Object.fromEntries(feePools.map((p, i) => [p, first(r[at + i])]));
  let leftoverUsd = 0;
  left.forEach((a, i) => {
    const amount = first(r[at + feePools.length + 2 * i]), tick = tickOf(r[at + feePools.length + 2 * i + 1]), h = s.held[a];
    if (!amount) return;
    if (tick === null || !s.meta[a]) return warn(`sisa ${s.meta[a] ? s.meta[a].symbol : a.slice(0, 8)} belum kebaca harganya`);
    leftoverUsd += Number(amount) / 10 ** s.meta[a].decimals * pricer(h, s.meta, eth).px(tick);
  });

  const build = () => {
    const groups = {};
    for (const p of good) if (slot[p.pool]) (groups[p.dex.key + ":" + p.pool] = groups[p.dex.key + ":" + p.pool] || []).push(p);
    const rows = Object.values(groups).map(list => {
      const pool = list[0].pool, lpFee = pool.length === 66 ? uint(words(slot[pool])[3]) & 0xFFFFFFn : fee[pool];
      return rowOf(list, tickOf(slot[pool]), lpFee === null || lpFee === undefined ? null : Number(lpFee) / 1e4, supply[sideOf(list[0]).base], s.meta, eth, s.born || {});
    }).sort((a, b) => b.valueUsd - a.valueUsd);
    return totals({ wallet, at: Date.now(), rows, balances, ethUsd: eth, leftoverUsd, warnings });
  };
  for (const p of pools) if (!slot[p]) warn(`harga pool ${p.slice(0, 10)}… nggak kebaca`);
  if (onEarly) onEarly(build());
  file.write(s);   // iOS may stop a slow widget: keep the ids found so far
  try { await readHistory(good, s, num(v[7]), Date.now() + (config.runsInWidget ? 6000 : 60000)); }
  catch (e) { }   // the deposit stays "--" and is looked up again next time
  const data = build();
  const live = new Set(positions.map(p => p.dex.key + ":" + p.id));
  if (!warnings.length) for (const k of Object.keys(s.born || {})) if (!live.has(k)) delete s.born[k];
  data.changes = rangeChanges(s, data.rows);
  s.last = { ...data, changes: [] };
  file.write(s);
  return data;
}

function rowOf(list, tick, lpFeePct, supply, meta, eth, bornAll) {
  const p0 = list[0], pr = pricer(p0, meta, eth), dec = meta[pr.base].decimals;
  let valueUsd = 0, feesUsd = 0, depositUsd = 0, below = 0, inRangeCount = 0, openedAt = null;
  for (const p of list) {
    valueUsd += pr.usd(...amountsOf(p.L, tick, p.lo, p.hi), tick);
    feesUsd = feesUsd === null || !p.fees ? null : feesUsd + pr.usd(...p.fees, tick);
    const born = bornAll[p.dex.key + ":" + p.id], dep = depositOf(p, born, meta);
    depositUsd = depositUsd === null || dep === null ? null : depositUsd + dep;
    if (born) openedAt = Math.min(openedAt || Infinity, born.at);
    if (tick >= p.lo && tick < p.hi) inRangeCount++;
    if (pr.quoteIs0 ? tick >= p.hi : tick < p.lo) below++;
  }
  const lo = Math.min(...list.map(p => p.lo)), hi = Math.max(...list.map(p => p.hi)), price = pr.px(tick), [min, max] = [pr.px(lo), pr.px(hi)].sort((a, b) => a - b);
  const pnlUsd = depositUsd === null || feesUsd === null ? null : valueUsd + feesUsd - depositUsd;
  const cap = p => supply ? Number(supply) / 10 ** dec * p : null, ageHours = openedAt ? (Date.now() - openedAt) / 3.6e6 : null;
  return {
    id: p0.dex.key + ":" + p0.pool, ids: list.map(p => p.id).sort((a, b) => a - b), pool: p0.pool, venue: p0.dex.name, symbol: meta[pr.base].symbol, quoteSymbol: meta[pr.quote].symbol, lpFeePct,
    posCount: list.length, inRangeCount, state: inRangeCount || (tick >= lo && tick < hi) ? "in" : below === list.length ? "below" : "above",
    tick, tickLower: lo, tickUpper: hi, rangePct: (price - min) / (max - min) * 100, widthPct: (max - min) / min * 100,
    valueUsd, feesUsd, depositUsd, pnlUsd, pnlPct: pnlUsd === null ? null : pnlUsd / depositUsd * 100, openedAt, ageHours,
    feePctDay: feesUsd !== null && depositUsd && ageHours > 0.05 ? feesUsd / depositUsd * 100 / (ageHours / 24) : null,
    mcapUsd: cap(price), capLo: cap(min), capHi: cap(max),
  };
}

function totals(d) {
  // A total with one unknown part is unknown, not smaller.
  const sum = k => d.rows.some(r => r[k] === null) ? null : d.rows.reduce((a, r) => a + r[k], 0);
  d.valueUsd = sum("valueUsd");
  d.feesUsd = sum("feesUsd");
  d.depositUsd = sum("depositUsd");
  d.pnlUsd = sum("pnlUsd");
  d.pnlPct = d.pnlUsd !== null && d.depositUsd ? d.pnlUsd / d.depositUsd * 100 : null;
  d.stableUsd = d.balances.usdt0 + d.balances.usdc + d.balances.usdg;
  d.ethAmount = d.balances.eth + d.balances.weth;
  d.lpUsd = d.rows.reduce((a, r) => a + r.valueUsd + (r.feesUsd || 0), 0);
  d.netWorthUsd = d.lpUsd + d.stableUsd + d.ethAmount * d.ethUsd + d.leftoverUsd;
  d.inRange = d.rows.filter(r => r.state === "in").length;
  d.nfts = d.rows.reduce((a, r) => a + r.posCount, 0);
  return d;
}

// What changed since the last run, for notifications: out of range, back in.
function rangeChanges(s, rows) {
  const prev = s.states || {}, ch = [];
  s.states = {};
  for (const r of rows) {
    s.states[r.id] = r.state;
    if (prev[r.id] && prev[r.id] !== r.state) ch.push({ row: r, to: r.state });
  }
  return ch;
}

const fileOf = wallet => store("ink-portfolio-" + wallet.slice(2, 12) + ".json");
function store(name) {
  const fm = FileManager.local();
  const path = fm.joinPath(fm.documentsDirectory(), name);
  return {
    read(fallback) { try { return fm.fileExists(path) ? JSON.parse(fm.readString(path)) : fallback; } catch (e) { return fallback; } },
    write(v) { try { fm.writeString(path, JSON.stringify(v)); } catch (e) { } },
  };
}

// ----------------------------- formatting -----------------------------------
function fmtUsd(v, sign = false) {
  if (v === null || v === undefined || !isFinite(v)) return "--";
  const s = sign ? (v > 0 ? "+" : v < 0 ? "-" : "") : (v < 0 ? "-" : "");
  const a = Math.abs(v);
  const body = a >= 1e9 ? (a / 1e9).toFixed(2) + "B" : a >= 1e6 ? (a / 1e6).toFixed(2) + "M" : a >= 1e4 ? (a / 1e3).toFixed(1) + "K"
    : a >= 100 ? a.toFixed(0) : a >= 1 ? a.toFixed(2) : a.toFixed(3);
  return s + "$" + body;
}
const fmtPct = (v, d = 1, sign = true) => v === null || v === undefined || !isFinite(v) ? "--" : (sign && v > 0 ? "+" : "") + v.toFixed(d) + "%";
const fmtAge = h => h === null || h === undefined ? "?" : h < 1 ? Math.round(h * 60) + "m" : h < 48 ? h.toFixed(1) + "j" : Math.round(h / 24) + "h";
const hhmm = t => { const d = new Date(t); return String(d.getHours()).padStart(2, "0") + ":" + String(d.getMinutes()).padStart(2, "0"); };

const COLORS = {
  bg0: "#11131A", bg1: "#07080C", text: "#E9EDF5", muted: "#8B93A7", faint: "#5B6274",
  green: "#30D158", red: "#FF453A", pink: "#FF375F", amber: "#FFD60A", blue: "#64D2FF", accent: "#C3F53C",
};
const col = k => new Color(COLORS[k] || k);
function widgetBase(title) {
  const w = new ListWidget();
  const g = new LinearGradient();
  g.colors = [col("bg0"), col("bg1")];
  g.locations = [0, 1];
  w.backgroundGradient = g;
  w.setPadding(12, 14, 12, 14);
  return w;
}
function addText(stack, text, size, color = "text", weight = "regular", mono = false) {
  const t = stack.addText(String(text));
  t.font = mono ? (weight === "bold" ? Font.boldMonospacedSystemFont(size) : Font.regularMonospacedSystemFont(size))
    : weight === "bold" ? Font.boldSystemFont(size) : weight === "medium" ? Font.mediumSystemFont(size) : Font.systemFont(size);
  t.textColor = col(color);
  t.lineLimit = 1;
  t.minimumScaleFactor = 0.6;
  return t;
}
function errorWidget(title, e) {
  const w = widgetBase();
  addText(w, title, 13, "text", "bold");
  w.addSpacer(6);
  const t = addText(w, "Gagal: " + String(e && e.message || e).slice(0, 140), 11, "red");
  t.lineLimit = 4;
  w.addSpacer();
  addText(w, "coba lagi " + hhmm(Date.now() + 15 * 60000), 9, "faint");
  w.refreshAfterDate = new Date(Date.now() + 15 * 60000);
  return w;
}
const dexUrl = pool => "https://dexscreener.com/ink/" + pool;
const STATE_TEXT = { in: "in range", above: "di atas range", below: "di bawah range" };
const STATE_COLOR = { in: "green", above: "amber", below: "red" };
function stateLong(r) {
  if (r.state === "in") return `in range · ${r.inRangeCount}/${r.posCount} NFT dapet fee`;
  if (r.state === "above") return `harga di ATAS range: 100% ${r.quoteSymbol}, fee berhenti`;
  return `harga di BAWAH range: pegang ${r.symbol}`;
}

async function notifyChanges(data) {
  if (!SETTINGS.NOTIFY_RANGE) return;
  for (const c of data.changes || []) {
    try {
      const n = new Notification();
      n.title = `Ink · ${c.row.symbol}: ${STATE_TEXT[c.to]}`;
      n.body = `${stateLong(c.row)} · PnL ${money(c.row.pnlUsd, true)} (${fmtPct(c.row.pnlPct)})`;
      n.openURL = dexUrl(c.row.pool);
      await n.schedule();
    } catch (e) { }
  }
}

// ----------------------------- wallet ---------------------------------------
const validWallet = s => /^0x[0-9a-fA-F]{40}$/.test(String(s || "").trim());
function savedWallet() {
  try { return Keychain.contains(KEYCHAIN_WALLET) ? Keychain.get(KEYCHAIN_WALLET) : null; } catch (e) { return null; }
}
async function askWallet(current) {
  const a = new Alert();
  a.title = "Alamat wallet (dipakai di Ink)";
  a.message = "Alamat publik aja (0x…, 42 karakter). JANGAN private key: script ini baca doang.";
  a.addTextField("0x…", current || "");
  a.addAction("Simpan");
  a.addCancelAction("Batal");
  if (await a.presentAlert() === -1) return null;
  const v = a.textFieldValue(0).trim();
  if (!validWallet(v)) {
    const e = new Alert(); e.title = "Bukan alamat wallet"; e.message = "Harus 0x + 40 karakter hex."; e.addAction("OK"); await e.presentAlert();
    return null;
  }
  Keychain.set(KEYCHAIN_WALLET, v.toLowerCase());
  return v.toLowerCase();
}

// ----------------------------- widget ---------------------------------------
const money = (v, sign = false) => {
  if (v === null || v === undefined || !isFinite(v)) return "--";
  const a = Math.abs(v), s = v < 0 ? "-" : sign && v > 0 ? "+" : "";
  return "$" + s + a.toLocaleString("en-US", { minimumFractionDigits: 2, maximumFractionDigits: 2 });
};
const ageText = h => h === null || h === undefined ? "--" : h < 1 ? Math.round(h * 60) + "m" : h < 24 ? h.toFixed(1) + "h" : (h / 24).toFixed(1) + "d";
const pnlColor = v => v === null || v === undefined ? "muted" : v >= 0 ? "green" : "red";

function rangeBar(r, w = 54, h = 14) {
  const ctx = new DrawContext();
  ctx.size = new Size(w, h);
  ctx.opaque = false;
  ctx.respectScreenScale = true;
  const c = STATE_COLOR[r.state];
  ctx.setFillColor(new Color(COLORS[c], 0.45));
  ctx.fillRect(new Rect(0, h / 2 - 2, w, 4));
  const pct = r.rangePct === null ? 50 : Math.max(0, Math.min(100, r.rangePct));
  ctx.setFillColor(col(c));
  ctx.fillRect(new Rect(Math.min(w - 3, Math.max(0, pct / 100 * w - 1.5)), 0, 3, h));
  return ctx.getImage();
}

function cell(row, width, text, size, color, align = "right", weight = "medium") {
  const c = row.addStack();
  c.size = new Size(width, 0);
  if (align === "right") c.addSpacer();
  const t = addText(c, text, size, color, weight);
  if (align === "center") { c.addSpacer(); }
  if (align === "left") c.addSpacer();
  return t;
}
const rangeLabel = r => r.state === "in" ? (r.rangePct !== null ? Math.round(r.rangePct) + "%" : "in") : r.state === "above" ? "▲" : "▼";

// When the numbers were read, and whether they are old or incomplete.
function freshness(d) {
  if (d.stale) return ["STALE " + hhmm(d.at), "red"];
  if (d.warnings.length) return ["Belum lengkap " + hhmm(d.at), "amber"];
  return ["Updated " + hhmm(d.at), "green"];
}
const idleLines = d => [
  [`posisi ${money(d.lpUsd)}`, "text"],
  [`USD nganggur ${money(d.stableUsd)}`, "blue"],
  [`ETH ${d.ethAmount.toFixed(4)} (${money(d.ethAmount * d.ethUsd)})`, "muted"],
  ...(d.leftoverUsd >= 0.005 ? [[`shitters ${money(d.leftoverUsd)}`, "muted"]] : []),
];
const allIn = d => d.inRange === d.rows.length ? "green" : "amber";
const emptyText = d => d.warnings.length ? "Posisi belum kebaca semua, buka di app." : "Nggak ada posisi LP terbuka.";

function buildWidget(data) {
  const fam = config.widgetFamily || "medium", big = fam === "large" || fam === "extraLarge";
  const w = widgetBase(), [fresh, freshColor] = freshness(data);
  w.url = "scriptable:///run/" + encodeURIComponent(Script.name());
  w.refreshAfterDate = new Date(Date.now() + (data.stale ? 5 : 10) * 60000);
  const h = w.addStack();
  h.centerAlignContent();

  if (fam === "small") {
    addText(h, "🐙", 11); h.addSpacer(4); addText(h, "Ink", 11, "text", "bold"); h.addSpacer(); addText(h, fresh.replace("Updated ", "").replace("Belum lengkap", "±"), 9, freshColor);
    w.addSpacer(6);
    addText(w, "NET WORTH", 9, "pink", "bold");
    addText(w, money(data.netWorthUsd), 20, "text", "bold");
    w.addSpacer(4);
    addText(w, `PnL ${money(data.pnlUsd, true)} ${fmtPct(data.pnlPct)}`, 11, pnlColor(data.pnlUsd), "medium");
    addText(w, `fees ${money(data.feesUsd)}`, 11, "green", "medium");
    w.addSpacer();
    for (const [t, c] of idleLines(data).slice(0, 2)) addText(w, t, 10, c, "medium");
    addText(w, `in range ${data.inRange}/${data.rows.length}`, 10, allIn(data), "medium");
    return w;
  }

  addText(h, "🐙", big ? 15 : 12);
  h.addSpacer(6);
  addText(h, `Ink · ${data.wallet.slice(0, 6)}…${data.wallet.slice(-4)}`, big ? 15 : 12, "text", "bold");
  h.addSpacer();
  addText(h, fresh, big ? 12 : 10, freshColor, "medium");
  w.addSpacer(big ? 8 : 4);
  const nw = w.addStack();
  nw.topAlignContent();
  const l = nw.addStack(); l.layoutVertically();
  addText(l, "NET WORTH", big ? 12 : 9, "pink", "bold");
  addText(l, money(data.netWorthUsd), big ? 30 : 22, "text", "bold");
  nw.addSpacer();
  const r = nw.addStack(); r.layoutVertically();
  for (const [t, c] of idleLines(data)) addText(r, t, big ? 11 : 9, c, "medium").rightAlignText();
  w.addSpacer(big ? 10 : 5);

  const tot = w.addStack();
  const part = (label, value, color, width) => {
    const c = tot.addStack(); c.layoutVertically(); if (width) c.size = new Size(width, 0);
    addText(c, label, big ? 10 : 8, "faint", "medium");
    addText(c, value, big ? 16 : 13, color, "bold");
  };
  part(`LP · ${data.nfts}`, money(data.valueUsd), "text", big ? 92 : 84);
  part("FEES", money(data.feesUsd), "green", big ? 64 : 62);
  part("PNL", `${money(data.pnlUsd, true)} ${fmtPct(data.pnlPct)}`, pnlColor(data.pnlUsd));
  tot.addSpacer();
  part("IN RANGE", `${data.inRange}/${data.rows.length}`, allIn(data));
  w.addSpacer(big ? 12 : 5);

  if (!data.rows.length) addText(w, emptyText(data), 11, data.warnings.length ? "amber" : "muted");
  const line = (p, fs, W) => {
    const s = w.addStack(); s.centerAlignContent(); s.url = dexUrl(p.pool);
    cell(s, W.sym, p.symbol, fs + 1, "text", "left", "bold");
    cell(s, W.val, money(p.valueUsd), fs, "text");
    cell(s, W.pnl, money(p.pnlUsd, true), fs, pnlColor(p.pnlUsd));
    if (W.fee) {
      cell(s, W.fee, money(p.feesUsd), fs, "green");
      cell(s, W.fpd, p.feePctDay !== null ? p.feePctDay.toFixed(2) + "%" : "--", fs, "muted");
      cell(s, W.age, ageText(p.ageHours), fs, "muted");
    }
    s.addSpacer(big ? 4 : 8);
    s.addImage(rangeBar(p, W.bar, 12)).imageSize = new Size(W.bar, 12);
    cell(s, W.pct, rangeLabel(p), fs - 1, STATE_COLOR[p.state]);
  };
  const n = fam === "extraLarge" ? 10 : big ? 9 : 2;
  if (big && data.rows.length) {
    const W = fam === "extraLarge" ? { sym: 90, val: 78, pnl: 64, fee: 56, fpd: 52, age: 40, bar: 70, pct: 40 } : { sym: 66, val: 56, pnl: 46, fee: 40, fpd: 38, age: 28, bar: 28, pct: 28 };
    const hr = w.addStack();
    cell(hr, W.sym, "", 8, "faint");
    for (const [k, t] of [["val", "VALUE"], ["pnl", "PNL"], ["fee", "FEES"], ["fpd", "FEE%/D"], ["age", "AGE"]]) cell(hr, W[k], t, 8, "faint", "right", "bold");
    hr.addSpacer(4);
    cell(hr, W.bar + W.pct, "RANGE", 8, "faint", "left", "bold");
    w.addSpacer(4);
    for (const p of data.rows.slice(0, n)) { line(p, fam === "extraLarge" ? 12 : 10, W); w.addSpacer(5); }
  } else for (const p of data.rows.slice(0, n)) { line(p, 11, { sym: 70, val: 70, pnl: 62, bar: 48, pct: 32 }); w.addSpacer(3); }
  if (big && data.rows.length > n) addText(w, `+${data.rows.length - n} pool lagi: buka di app`, 9, "faint");
  w.addSpacer();
  if (big || data.rows.length < 2) addText(w, data.stale ? "RPC Ink nggak kejawab, ini angka terakhir. Dicoba lagi sebentar." : `All values USD · Ink · ${data.rows.length} pool / ${data.nfts} NFT · baca doang ${VERSION.split(" ")[0]}`, 9, data.stale ? "red" : "faint");
  return w;
}

// ----------------------------- table ----------------------------------------
async function showTable(wallet) {
  const t = new UITable();
  t.showSeparators = true;
  let data = null, err = null, loading = false;
  const reload = async () => {
    if (loading) return;
    loading = true; err = null; render();
    const mine = wallet;
    try { data = await load(mine, early => { data = early; render("baca modal awal…"); }); await notifyChanges(data); }
    catch (e) { err = e; data = data || lastGood(mine); if (data) data.stale = true; }
    loading = false; render();
  };
  const plain = (title, height, color, size, subtitle) => {
    const r = new UITableRow(); r.height = height;
    const x = r.addText(title, subtitle); x.titleColor = col(color); x.titleFont = Font.systemFont(size); x.subtitleFont = Font.systemFont(10); x.subtitleColor = col("faint");
    t.addRow(r);
  };
  function render(busy = "membaca chain…") {
    t.removeAllRows();
    const h = new UITableRow();
    h.isHeader = true; h.height = 64;
    const c = h.addText("🐙 Ink Portfolio", loading ? busy : `${wallet.slice(0, 6)}…${wallet.slice(-4)} · ${data ? freshness(data)[0] : "gagal"} · baca doang`);
    c.titleFont = Font.boldSystemFont(18); c.subtitleColor = col(!loading && data ? freshness(data)[1] : "muted");
    t.addRow(h);
    if (data) {
      const nw = new UITableRow(); nw.height = 60;
      const n1 = nw.addText(money(data.netWorthUsd), "net worth"); n1.titleFont = Font.boldSystemFont(22); n1.subtitleColor = col("pink"); n1.widthWeight = 42;
      const n2 = nw.addText(`posisi ${money(data.lpUsd)}`, idleLines(data).slice(1).map(x => x[0]).join(" · "));
      n2.rightAligned(); n2.widthWeight = 58; n2.titleFont = Font.mediumSystemFont(14); n2.subtitleColor = col("muted"); n2.subtitleFont = Font.systemFont(11);
      t.addRow(nw);
      const s = new UITableRow(); s.height = 60;
      const a = s.addText(money(data.valueUsd), "nilai LP"); a.titleFont = Font.mediumSystemFont(15); a.subtitleColor = col("muted"); a.widthWeight = 30;
      const b = s.addText(`${money(data.pnlUsd, true)} ${fmtPct(data.pnlPct)}`, `PnL · deposit ${money(data.depositUsd)}`);
      b.titleColor = col(pnlColor(data.pnlUsd)); b.titleFont = Font.mediumSystemFont(15); b.subtitleColor = col("muted"); b.widthWeight = 42;
      const d = s.addText(money(data.feesUsd), "fee belum claim"); d.titleFont = Font.mediumSystemFont(15); d.subtitleColor = col("muted"); d.widthWeight = 28; d.rightAligned();
      t.addRow(s);
      const q = data.balances;
      plain(`${q.usdc.toFixed(2)} USDC · ${q.usdt0.toFixed(2)} USDT0${q.usdg >= 0.005 ? " · " + q.usdg.toFixed(2) + " USDG" : ""} · ${q.eth.toFixed(4)} ETH${q.weth >= 0.00005 ? " · " + q.weth.toFixed(4) + " WETH" : ""} · ETH $${data.ethUsd.toFixed(0)}`, 34, "muted", 12);
    }
    const b = new UITableRow(); b.height = 44;
    const btn = (label, fn) => { const x = b.addButton(label); x.widthWeight = 50; x.onTap = fn; };
    btn("⟳ Refresh", () => reload());
    btn("Ganti wallet", async () => { if (loading) return; const v = await askWallet(wallet); if (v) { wallet = v; data = null; reload(); } });
    t.addRow(b);
    if (err) plain(`Gagal baca: ${String(err.message || err).slice(0, 160)}${data ? ". Yang di bawah angka terakhir jam " + hhmm(data.at) + "." : ""}`, 70, "red", 13);
    if (data) {
      if (data.warnings.length) plain("Belum lengkap, total di atas bisa kurang: " + data.warnings.slice(0, 4).join("; ") + (data.warnings.length > 4 ? ` (+${data.warnings.length - 4})` : ""), 80, "amber", 12);
      if (!data.rows.length) plain(emptyText(data), 50, "muted", 14);
      for (const r of data.rows) t.addRow(positionRow(r));
      plain(`Ink Portfolio ${VERSION} · RPC ${RPC_CALLS} call`, 54, "faint", 10, "Satu baris = satu pool. PnL = nilai + fee belum claim − deposit waktu buka. Fee yang udah di-claim nggak ikut. Transaksi tetap dari LP Terminal.");
    }
    t.reload();
  }
  render();
  const shown = t.present(false);
  await reload();
  await shown;
}

function positionRow(r) {
  const row = new UITableRow();
  row.height = 62;
  row.dismissOnSelect = false;
  const a = row.addText(`${r.symbol} · ${r.quoteSymbol}${r.posCount > 1 ? "  ×" + r.posCount : ""}`,
    `${STATE_TEXT[r.state]}${r.state === "in" ? " " + Math.round(r.rangePct) + "%" : ""} · ${r.venue}${r.lpFeePct !== null ? " " + +r.lpFeePct.toFixed(2) + "%" : ""}`);
  a.widthWeight = 44; a.titleFont = Font.boldSystemFont(15); a.subtitleColor = col(STATE_COLOR[r.state]); a.subtitleFont = Font.systemFont(11);
  const b = row.addText(money(r.valueUsd), `fee ${money(r.feesUsd)}${r.feePctDay !== null ? " · " + r.feePctDay.toFixed(2) + "%/hari" : ""}`);
  b.widthWeight = 28; b.rightAligned(); b.titleFont = Font.regularMonospacedSystemFont(13); b.subtitleColor = col("green"); b.subtitleFont = Font.systemFont(11);
  const bad = SETTINGS.ALERT_PNL_PCT !== null && r.pnlPct !== null && r.pnlPct <= SETTINGS.ALERT_PNL_PCT;
  const c = row.addText((bad ? "⚠︎ " : "") + money(r.pnlUsd, true), fmtPct(r.pnlPct));
  c.widthWeight = 28; c.rightAligned(); c.titleFont = Font.regularMonospacedSystemFont(13);
  c.titleColor = col(pnlColor(r.pnlUsd)); c.subtitleColor = c.titleColor; c.subtitleFont = Font.systemFont(11);
  row.onSelect = () => positionDetail(r);
  return row;
}

async function positionDetail(r) {
  const al = new Alert();
  al.title = `${r.symbol} / ${r.quoteSymbol}`;
  al.message = [
    stateLong(r),
    r.state === "in" ? `harga di ${Math.round(r.rangePct)}% range (0% = bawah, 100% = atas)` : "",
    r.mcapUsd ? `mcap range ${fmtUsd(r.capLo)} – ${fmtUsd(r.capHi)} · sekarang ${fmtUsd(r.mcapUsd)}` : "",
    `lebar ${r.widthPct.toFixed(1)}% · tick ${r.tickLower} → ${r.tickUpper} · sekarang ${r.tick}`,
    `nilai ${money(r.valueUsd)} · fee belum claim ${money(r.feesUsd)}${r.feePctDay !== null ? " (" + r.feePctDay.toFixed(2) + "%/hari)" : ""}`,
    `deposit ${money(r.depositUsd)} · PnL ${money(r.pnlUsd, true)} (${fmtPct(r.pnlPct)})`,
    `umur ${ageText(r.ageHours)}${r.openedAt ? " · dibuka " + new Date(r.openedAt).toLocaleString() : ""}`,
    `${r.venue}${r.lpFeePct !== null ? " · fee LP " + +r.lpFeePct.toFixed(2) + "%" : ""} · NFT #${r.ids.join(", #")}`,
    "Close / claim / re-entry / flip: dari LP Terminal di Mac.",
  ].filter(Boolean).join("\n");
  al.addAction("DexScreener");
  al.addAction("Salin alamat pool");
  al.addCancelAction("Tutup");
  const i = await al.presentSheet();
  if (i === 0) Safari.open(dexUrl(r.pool));
  else if (i === 1) Pasteboard.copy(r.pool);
}

// ----------------------------- main -----------------------------------------
const lastGood = wallet => { const d = fileOf(wallet).read({}).last; return d ? { ...d, stale: true } : null; };
async function main() {
  const param = String(args.widgetParameter || (args.queryParameters || {}).wallet || "").trim();
  let wallet = validWallet(param) ? param.toLowerCase() : savedWallet();
  if (config.runsInWidget) {
    let w;
    if (!wallet) {
      w = widgetBase();
      addText(w, "🐙 INK LP", 12, "accent", "bold");
      w.addSpacer(6);
      addText(w, "Buka script ini sekali di app Scriptable buat isi alamat wallet.", 11, "muted").lineLimit = 4;
      w.url = "scriptable:///run/" + encodeURIComponent(Script.name());
    } else {
      try { const data = await load(wallet); await notifyChanges(data); w = buildWidget(data); }
      catch (e) { const old = lastGood(wallet); w = old ? buildWidget(old) : errorWidget("Ink Portfolio", e); }
    }
    Script.setWidget(w);
  } else {
    if (!wallet) wallet = await askWallet("");
    if (wallet) await showTable(wallet);
  }
  Script.complete();
}

if (!globalThis.__INK_NO_MAIN__) await main();

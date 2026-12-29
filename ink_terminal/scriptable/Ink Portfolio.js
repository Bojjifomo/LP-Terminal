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
//   - 📊 Profit (di app): untung/rugi yang udah jadi per hari, per koin, per trade,
//     win rate, dan asalnya (fee, harga + swap, gas). Dihitung dari semua transaksi
//     wallet ini di chain. Abis dibuka sekali, widget large ikut nampilin 7 hari.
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
const VERSION = "1.1 (Des 2026)";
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

const topicOf = sig => "0x" + keccakText(sig);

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
function packCalls(calls, block) {
  const bodies = calls.map(([to, data]) => {
    const len = data.length / 2;
    return addrWord(to) + word(64) + word(len) + data.padEnd(Math.ceil(len / 32) * 64, "0");
  });
  let offs = "", pos = 32 * calls.length;
  for (const b of bodies) { offs += word(pos); pos += b.length / 2; }
  return [{ to: MULTICALL3, data: "0x" + sel("tryAggregate(bool,(address,bytes)[])") + word(0) + word(64) + word(calls.length) + offs + bodies.join("") }, tagOf(block)];
}
function unpackCalls(ret, count) {
  const h = ret.slice(2), at = byte => num(uint(h.slice(byte * 2, byte * 2 + 64))), arr = at(0), got = [];
  if (at(arr) !== count) throw new Error("Jawaban RPC Ink nggak lengkap");
  for (let k = 0; k < count; k++) {
    const t = arr + 32 + at(arr + 32 + 32 * k), b = t + at(t + 32), len = at(b);
    got.push(at(t) && len ? h.slice((b + 32) * 2, (b + 32 + len) * 2) : null);   // no code at that address: also null
  }
  return got;
}
async function multicall(calls, block, chunk = 120) {
  const parts = [];
  for (let i = 0; i < calls.length; i += chunk) parts.push(calls.slice(i, i + chunk));
  return [].concat(...await Promise.all(parts.map(async p => unpackCalls(await rpc("eth_call", packCalls(p, block)), p.length))));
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
// What a profit is counted per: the token that is not money. A pool of two money tokens is its own "coin".
const coinOf = k => { const s = sideOf(k); return !s ? null : QUOTE_RANK[s.base] ? k.pool : s.base; };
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
  const leftBy = {};
  left.forEach((a, i) => {
    const amount = first(r[at + feePools.length + 2 * i]), tick = tickOf(r[at + feePools.length + 2 * i + 1]), h = s.held[a];
    if (!amount) return;
    if (tick === null || !s.meta[a]) return warn(`sisa ${s.meta[a] ? s.meta[a].symbol : a.slice(0, 8)} belum kebaca harganya`);
    leftBy[a] = Number(amount) / 10 ** s.meta[a].decimals * pricer(h, s.meta, eth).px(tick);
    leftoverUsd += leftBy[a];
  });

  const build = () => {
    const groups = {};
    for (const p of good) if (slot[p.pool]) (groups[p.dex.key + ":" + p.pool] = groups[p.dex.key + ":" + p.pool] || []).push(p);
    const rows = Object.values(groups).map(list => {
      const pool = list[0].pool, lpFee = pool.length === 66 ? uint(words(slot[pool])[3]) & 0xFFFFFFn : fee[pool];
      return rowOf(list, tickOf(slot[pool]), lpFee === null || lpFee === undefined ? null : Number(lpFee) / 1e4, supply[sideOf(list[0]).base], s.meta, eth, s.born || {});
    }).sort((a, b) => b.valueUsd - a.valueUsd);
    return totals({ wallet, at: Date.now(), rows, balances, ethUsd: eth, leftoverUsd, leftBy, warnings });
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
    id: p0.dex.key + ":" + p0.pool, coin: coinOf(p0), ids: list.map(p => p.id).sort((a, b) => a - b), pool: p0.pool, venue: p0.dex.name, symbol: meta[pr.base].symbol, quoteSymbol: meta[pr.quote].symbol, lpFeePct,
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

// ----------------------------- profit ------------------------------------------
// Every transaction this wallet ever sent, found by where its nonce goes up. Per coin the money that
// really left and came back is added up, so fees, price loss, swap slippage and gas are all in it.
const V4_POOL_MANAGER = "0x360e68faccca8ca495c1b759fd9eee466db9fb32";
const TRANSFER = topicOf("Transfer(address,address,uint256)"), MODIFY = topicOf("ModifyLiquidity(bytes32,address,int24,int24,int256,bytes32)");
const INCREASE = topicOf("IncreaseLiquidity(uint256,uint128,uint256,uint256)"), DECREASE = topicOf("DecreaseLiquidity(uint256,uint128,uint256,uint256)"), COLLECT = topicOf("Collect(uint256,address,uint256,uint256)");
const profitFile = wallet => store("ink-profit-" + wallet.slice(2, 12) + ".json");
const STABLE = a => QUOTE_RANK[a] >= 3, isEth = a => a === ZERO || a === WETH;

// Many reads in one request. Only the first RPC takes big batches; the second takes small ones.
// Both have a speed limit, so a refusal waits a moment before the next try.
const pause = ms => typeof Timer === "undefined" ? Promise.resolve() : new Promise(done => Timer.schedule(ms, false, done));
async function batch(list) {
  const out = [];
  for (let i = 0; i < list.length;) {
    let last, done = false;
    for (const [url, size, wait] of [[RPCS[0], 100, 0], [RPCS[0], 100, 1000], [RPCS[0], 50, 2500], [RPCS[1], 15, 1100], [RPCS[1], 15, 2000]]) {
      if (wait) await pause(wait);
      const part = list.slice(i, i + size);
      try {
        RPC_CALLS++;
        const req = new Request(url);
        req.timeoutInterval = config.runsInWidget ? 8 : 20;
        req.headers = { "Accept": "application/json", "Content-Type": "application/json" };
        req.method = "POST";
        req.body = JSON.stringify(part.map(([method, params], id) => ({ jsonrpc: "2.0", id, method, params })));
        const j = await req.loadJSON();
        if (!Array.isArray(j) || j.length !== part.length) throw new Error((j && (j.message || (j.error && j.error.message))) || "Riwayat Ink nggak kebaca");
        const got = new Array(part.length);
        for (const x of j) { if (x.error || x.result === undefined || x.result === null) throw new Error((x.error && x.error.message) || "Riwayat Ink nggak kebaca"); got[x.id] = x.result; }
        out.push(...got); i += part.length; done = true;
        break;
      } catch (e) { last = e; }
    }
    if (!done) throw last;
  }
  return out;
}
async function multicallAt(jobs) {   // [{ block, calls }] → one answer list per job
  const got = await batch(jobs.map(j => ["eth_call", packCalls(j.calls, j.block)]));
  return got.map((g, i) => unpackCalls(g, jobs[i].calls.length));
}

async function sentBlocks(wallet, from, nonce, head, headNonce) {
  const found = [];
  let open = headNonce > nonce ? [[from, nonce, head, headNonce]] : [];
  while (open.length) {
    const next = [], ask = [];
    for (const g of open) {
      const [lo, , hi] = g;
      if (hi - lo <= 1) { found.push(hi); continue; }
      ask.push([g, [...new Set([1, 2, 3].map(i => lo + Math.floor((hi - lo) * i / 4)))].filter(b => b > lo && b < hi)]);
    }
    const got = (await batch(ask.flatMap(([, at]) => at.map(b => ["eth_getTransactionCount", [wallet, tagOf(b)]])))).map(x => parseInt(x, 16));
    let k = 0;
    for (const [[lo, a, hi, b], at] of ask) {
      let p = lo, n = a;
      for (const [q, m] of [...at.map(x => [x, got[k++]]), [hi, b]]) { if (m > n) next.push([p, n, q, m]); p = q; n = m; }
    }
    open = next;
  }
  return found.sort((a, b) => a - b);
}

async function syncProfit(wallet, note = () => { }) {
  const file = profitFile(wallet), p = file.read({ v: 1, block: 0, nonce: 0, txs: [], nft: {}, meta: {}, skipped: 0 });
  const h = await rpc("eth_blockNumber", []);
  // A few blocks back, so a second RPC that lags a little still has them.
  const head = parseInt(h, 16) - 3, headNonce = parseInt((await batch([["eth_getTransactionCount", [wallet, tagOf(head)]]]))[0], 16);
  if (headNonce > p.nonce) {
    note(`nyari ${headNonce - p.nonce} transaksi…`);
    const blocks = await sentBlocks(wallet, p.block, p.nonce, head, headNonce);
    for (let i = 0; i < blocks.length; i += 60) {      // saved per part: closing the app does not start over
      note(`baca transaksi ${i + 1}–${Math.min(blocks.length, i + 60)} dari ${blocks.length}…`);
      const part = blocks.slice(i, i + 60);
      await readTxs(wallet, p, part);
      p.block = part[part.length - 1];
      p.nonce = parseInt((await batch([["eth_getTransactionCount", [wallet, tagOf(p.block)]]]))[0], 16);
      file.write(p);
    }
  }
  p.block = Math.max(p.block, head);
  p.at = Date.now();
  file.write(p);
  return p;
}

async function readTxs(wallet, p, blocks) {
  const me = "0x" + addrWord(wallet), lower = x => String(x).toLowerCase();
  const raw = await batch(blocks.flatMap(b => [
    ["eth_getLogs", [{ fromBlock: tagOf(b), toBlock: tagOf(b), topics: [TRANSFER, null, me] }]],
    ["eth_getLogs", [{ fromBlock: tagOf(b), toBlock: tagOf(b), topics: [TRANSFER, me] }]],
    ["eth_getBalance", [wallet, tagOf(b - 1)]], ["eth_getBalance", [wallet, tagOf(b)]]]));
  const at = blocks.map((b, i) => ({ b, hashes: [...new Set([...raw[4 * i], ...raw[4 * i + 1]].map(l => l.transactionHash))], eth: uint(raw[4 * i + 3].slice(2)) - uint(raw[4 * i + 2].slice(2)) }));
  // An ETH-only step leaves no Transfer log. Approvals do not either, but they move no ETH worth naming.
  const quiet = at.filter(x => !x.hashes.length && (x.eth > 10n ** 14n || x.eth < -(10n ** 14n)));
  (await batch(quiet.map(x => ["eth_getBlockByNumber", [tagOf(x.b), true]]))).forEach((blk, i) => { quiet[i].hashes = blk.transactions.filter(t => lower(t.from) === wallet).map(t => t.hash); });
  const asked = at.flatMap(x => x.hashes.map(h => [x, h])), receipts = await batch(asked.map(([, h]) => ["eth_getTransactionReceipt", [h]]));
  const txs = [];
  receipts.forEach((r, i) => {
    const x = asked[i][0];
    if (lower(r.from) !== wallet || r.status !== "0x1") return;      // someone else's transfer to us is not a trade
    const gas = uint(r.gasUsed.slice(2)) * uint(r.effectiveGasPrice.slice(2)) + uint((r.l1Fee || "0x0").slice(2));
    const t = { h: r.transactionHash, b: x.b, gas, flow: {}, liq: {}, got: {}, pool: {} };
    for (const l of r.logs) {
      const a = lower(l.address), top = l.topics.map(lower), w = words(l.data), dex = V3_DEXS.find(d => d.npm === a);
      if (top[0] === TRANSFER && top.length === 3) {
        if (top[2] === me) t.flow[a] = (t.flow[a] || 0n) + uint(w[0]);
        if (top[1] === me) t.flow[a] = (t.flow[a] || 0n) - uint(w[0]);
      } else if (a === V4_POOL_MANAGER && top[0] === MODIFY && wordAddr(top[2].slice(2)) === V4_PM) {
        const k = "v4:" + uint(w[3]);
        t.liq[k] = (t.liq[k] || 0n) + int(w[2]);
        t.pool[k] = { pool: top[1], lo: num(int(w[0], 24)), hi: num(int(w[1], 24)) };
      } else if (dex && [INCREASE, DECREASE, COLLECT].includes(top[0])) {
        const k = dex.key + ":" + uint(top[1].slice(2)), g = t.got[k] = t.got[k] || [0n, 0n], sign = top[0] === COLLECT ? 1n : top[0] === DECREASE ? -1n : 0n;
        t.liq[k] = (t.liq[k] || 0n) + (top[0] === INCREASE ? uint(w[0]) : top[0] === DECREASE ? -uint(w[0]) : 0n);
        g[0] += sign * uint(w[1]); g[1] += sign * uint(w[2]);          // collected minus taken out = the fees
      }
    }
    txs.push(t);
  });
  for (const x of at) {      // ETH that moved in this block, gas put back
    const mine = txs.filter(t => t.b === x.b), moved = x.eth + mine.reduce((a, t) => a + t.gas, 0n);
    const target = mine.length < 2 ? mine[0] : mine.find(t => !Object.keys(t.flow).some(STABLE)) || mine[0];
    if (target && (moved > 10n ** 12n || moved < -(10n ** 12n))) target.flow[ZERO] = (target.flow[ZERO] || 0n) + moved;
  }

  // Which pool each NFT belongs to.
  const fresh = [...new Map(txs.flatMap(t => Object.keys(t.liq).filter(k => !p.nft[k]).map(k => [k, t]))).entries()];
  const v4 = fresh.filter(([k]) => k.startsWith("v4:")), v3 = fresh.filter(([k]) => !k.startsWith("v4:"));
  const keys = await multicall(v4.map(([k, t]) => call(V4_PM, "poolKeys(bytes25)", t.pool[k].pool.slice(2, 52).padEnd(64, "0"))));
  v4.forEach(([k, t], i) => { if (keys[i]) { const w = words(keys[i]); p.nft[k] = { ...t.pool[k], token0: wordAddr(w[0]), token1: wordAddr(w[1]) }; } });
  const dexOf = k => V3_DEXS.find(d => d.key === k.split(":")[0]), idOf = k => word(k.split(":")[1]);
  const pos = await multicallAt(v3.flatMap(([k, t]) => [t.b - 1, t.b].map(block => ({ block, calls: [call(dexOf(k).npm, "positions(uint256)", idOf(k))] }))));
  const seen = v3.map(([k], i) => { const h = pos[2 * i][0] || pos[2 * i + 1][0], w = h && words(h); return w && { k, token0: wordAddr(w[2]), token1: wordAddr(w[3]), tier: w[4], lo: num(int(w[5], 24)), hi: num(int(w[6], 24)) }; }).filter(Boolean);
  const pools = await multicall(seen.map(x => call(dexOf(x.k).factory, `getPool(address,address,${dexOf(x.k).tier})`, addrWord(x.token0), addrWord(x.token1), x.tier)));
  seen.forEach((x, i) => { if (pools[i]) p.nft[x.k] = { pool: wordAddr(words(pools[i])[0]), lo: x.lo, hi: x.hi, token0: x.token0, token1: x.token1 }; });

  const jobs = [];
  for (const t of txs) {
    const nfts = Object.keys(t.liq), coins = new Set([...nfts.map(k => p.nft[k] && coinOf(p.nft[k])), ...Object.keys(t.flow).filter(a => !QUOTE_RANK[a] && t.flow[a])]);
    if (!coins.size) continue;                                        // money in, money out, wrap: no trade
    if (coins.size > 1 || coins.has(null) || coins.has(undefined)) { p.skipped++; continue; }
    t.coin = [...coins][0];
    const from = p.nft[nfts[0]] || Object.values(p.nft).filter(x => coinOf(x) === t.coin).pop();
    t.k = from || null;
    t.old = nfts.filter(k => k.startsWith("v4:") && p.nft[k]);
    jobs.push(t);
  }
  await readTokens(jobs.flatMap(t => t.k ? [t.k.token0, t.k.token1] : [t.coin]), p.meta);
  const now = await multicallAt(jobs.map(t => ({ block: t.b, calls: [call(MULTICALL3, "getCurrentBlockTimestamp()"), slotCall(ETH_POOLS[0]), slotCall(ETH_POOLS[1]), ...(t.k ? [slotCall(t.k.pool)] : [])] })));
  // v4 pays fees together with the deposit, so what was owed is read one block earlier.
  const before = await multicallAt(jobs.map(t => ({ block: t.b - 1, calls: [call(MULTICALL3, "getCurrentBlockTimestamp()"), ...t.old.flatMap(k => {
    const x = p.nft[k], ticks = [word(x.lo), word(x.hi)];
    return [call(V4_SV, "getFeeGrowthInside(bytes32,int24,int24)", x.pool.slice(2), ...ticks), call(V4_SV, "getPositionInfo(bytes32,address,int24,int24,bytes32)", x.pool.slice(2), addrWord(V4_PM), ...ticks, idOf(k))];
  })] })));
  jobs.forEach((t, i) => {
    const eth = ethFrom(tickOf(now[i][1]), tickOf(now[i][2])), tick = t.k ? tickOf(now[i][3]) : null;
    const known = t.k && tick !== null && p.meta[t.k.token0] && p.meta[t.k.token1] && eth ? pricer(t.k, p.meta, eth) : null;
    let cash = 0, ok = true;
    for (const [a, v] of Object.entries(t.flow)) {
      if (STABLE(a)) cash += Number(v) / 1e6;
      else if (isEth(a)) { if (eth) cash += Number(v) / 1e18 * eth; else if (v) ok = false; }
    }
    if (!ok) { p.skipped++; return; }
    let fee = 0;
    t.old.forEach((k, j) => {
      const g = before[i][1 + 2 * j], q = before[i][2 + 2 * j];
      if (!g || !q || !known) return;
      const a = words(g).map(uint), b = words(q).map(uint);
      fee += known.usd(mod256(a[0] - b[1]) * b[0] >> 128n, mod256(a[1] - b[2]) * b[0] >> 128n, tick);
    });
    for (const g of Object.values(t.got)) if (known) fee += known.usd(g[0], g[1], tick);
    const dec = (p.meta[t.coin] || {}).decimals, units = Number(t.flow[t.coin] || 0n);
    p.txs.push({ h: t.h, b: t.b, t: num(first(now[i][0])) * 1000, coin: t.coin, cash, gas: eth ? Number(t.gas) / 1e18 * eth : 0, fee, tok: dec === undefined ? units : units / 10 ** dec,
      px: known && !QUOTE_RANK[t.coin] && p.meta[t.coin] ? known.px(tick) : null, liq: Object.fromEntries(Object.entries(t.liq).filter(([, v]) => v).map(([k, v]) => [k, v.toString()])) });
  });
  p.txs.sort((a, b) => a.b - b.b);
}

// One trade: from the first money into a coin until its LP is closed and its token is sold.
// A few tokens left over do not keep it open; selling them later still counts for that trade.
function tradesOf(p) {
  const open = {}, last = {}, out = [];
  for (const x of p.txs) {
    let t = open[x.coin];
    const adds = Object.values(x.liq).some(v => BigInt(v) > 0n);
    if (!t && !adds && last[x.coin] && x.tok <= 0) { const q = last[x.coin]; q.cash += x.cash - x.gas; q.gas += x.gas; q.txs.push(x); continue; }
    if (!t) { t = open[x.coin] = { coin: x.coin, from: x.t, cash: 0, gas: 0, fee: 0, tok: 0, tokMax: 0, spent: 0, live: {}, txs: [], nfts: new Set() }; out.push(t); }
    t.cash += x.cash - x.gas; t.gas += x.gas; t.fee += x.fee; t.tok += x.tok; t.txs.push(x);
    t.spent = Math.max(t.spent, -t.cash); t.tokMax = Math.max(t.tokMax, t.tok);
    for (const [k, v] of Object.entries(x.liq)) { t.nfts.add(k); t.live[k] = (BigInt(t.live[k] || 0) + BigInt(v)).toString(); if (BigInt(t.live[k]) <= 0n) delete t.live[k]; }
    const small = t.tok <= t.tokMax * 0.01 || (x.px !== null && t.tok * x.px < Math.max(1, t.spent * 0.02));
    if (!Object.keys(t.live).length && small) { t.to = x.t; last[x.coin] = t; delete open[x.coin]; }
  }
  return out;
}

const dayOf = ms => { const d = new Date(ms); d.setHours(0, 0, 0, 0); return d.getTime(); };
function analyse(p, data, days) {
  const cutoff = days ? dayOf(dayOf(Date.now()) - (days - 1) * 86400000 + 43200000) : 0, name = c => (p.meta[c] || {}).symbol || (() => { const k = Object.values(p.nft).find(x => x.pool === c); return k ? p.meta[k.token0].symbol + "/" + p.meta[k.token1].symbol : c.slice(0, 8); })();
  const all = tradesOf(p).map(t => ({ ...t, name: name(t.coin), nfts: [...t.nfts] })), closed = all.filter(t => t.to && t.to >= cutoff), sum = (l, f) => l.reduce((a, x) => a + f(x), 0);
  // Open trades: money so far plus what the LP, its fees and the token are worth now.
  const open = all.filter(t => !t.to).map(t => {
    const rows = data.rows.filter(r => r.coin === t.coin), fees = rows.some(r => r.feesUsd === null) ? null : sum(rows, r => r.feesUsd);
    const missing = data.warnings.length > 0 || fees === null || (!rows.length && Object.keys(t.live).length > 0) || (t.tok > t.tokMax * 0.01 && !QUOTE_RANK[t.coin] && data.leftBy[t.coin] === undefined && t.coin.length === 42 && !rows.length);
    const worth = missing ? null : sum(rows, r => r.valueUsd) + fees + (data.leftBy[t.coin] || 0);
    return { ...t, worth, profit: worth === null ? null : t.cash + worth, fee: fees === null ? null : t.fee + fees };
  });
  // Opened and closed again without a move is neither a win nor a loss.
  const flat = t => Math.abs(t.cash) < Math.max(0.05, t.spent * 0.0005), wins = closed.filter(t => t.cash > 0 && !flat(t)), losses = closed.filter(t => t.cash < 0 && !flat(t)), byDay = {}, byCoin = {};
  for (const t of closed) {
    const d = byDay[dayOf(t.to)] = byDay[dayOf(t.to)] || { at: dayOf(t.to), pnl: 0, n: 0 };
    d.pnl += t.cash; d.n++;
    const c = byCoin[t.coin] = byCoin[t.coin] || { name: t.name, pnl: 0, fee: 0, n: 0, wins: 0, losses: 0 };
    c.pnl += t.cash; c.fee += t.fee; c.n++; c.wins += wins.includes(t) ? 1 : 0; c.losses += losses.includes(t) ? 1 : 0;
  }
  const real = sum(closed, t => t.cash), fee = sum(closed, t => t.fee), gas = sum(closed, t => t.gas), openPnl = open.some(t => t.profit === null) ? null : sum(open, t => t.profit);
  const left = sum(Object.keys(data.leftBy).filter(c => !open.some(t => t.coin === c) && all.some(t => t.coin === c)), c => data.leftBy[c]);
  return { closed: closed.sort((a, b) => b.to - a.to), open, real, fee, gas, other: real - fee + gas, openPnl, left, wins: wins.length, losses: losses.length, even: closed.length - wins.length - losses.length,
    foreign: data.rows.filter(r => !open.some(t => t.coin === r.coin)).map(r => r.symbol),
    avgWin: wins.length ? sum(wins, t => t.cash) / wins.length : null, avgLoss: losses.length ? sum(losses, t => t.cash) / losses.length : null,
    hours: closed.length ? sum(closed, t => (t.to - t.from) / 3.6e6) / closed.length : null,
    days: Object.values(byDay).sort((a, b) => b.at - a.at), coins: Object.values(byCoin).sort((a, b) => b.pnl - a.pnl), skipped: p.skipped, since: p.txs.length ? p.txs[0].t : null };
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
  const a = Math.abs(v), s = a < 0.005 ? "" : v < 0 ? "-" : sign ? "+" : "";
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

function buildWidget(data, profit) {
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
  const n = (fam === "extraLarge" ? 10 : big ? 9 : 2) - (big && profit ? 3 : 0);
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
  if (big && profit) {
    const h2 = w.addStack(); h2.centerAlignContent();
    addText(h2, "PROFIT JADI · 7 HARI", 9, "pink", "bold"); h2.addSpacer();
    addText(h2, `${money(profit.real, true)} · win ${profit.win}${Date.now() - profit.at > 3 * 3.6e6 ? " · per " + clock(profit.at) : ""}`, 11, signColor(profit.real), "bold");
    w.addSpacer(4);
    const dr = w.addStack(), width = fam === "extraLarge" ? 102 : 48;
    for (let i = 6; i >= 0; i--) {
      const at = dayOf(dayOf(Date.now()) - i * 86400000 + 43200000), d = profit.days.find(x => x.at === at), c = dr.addStack();
      c.layoutVertically(); c.size = new Size(width, 0);
      addText(c, dayName(at), 8, "faint", "medium");
      addText(c, d ? (d.pnl < 0 ? "-" : "+") + Math.abs(d.pnl).toFixed(Math.abs(d.pnl) >= 100 ? 0 : 1) : "–", 12, d ? signColor(d.pnl) : "faint", "bold");
    }
    w.addSpacer(6);
  }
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
    const btn = (label, fn) => { const x = b.addButton(label); x.widthWeight = 33; x.onTap = fn; };
    btn("⟳ Refresh", () => reload());
    btn("📊 Profit", () => { if (data) showProfit(wallet, data); });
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

// ----------------------------- profit screen --------------------------------
const PERIODS = [[7, "7 hari"], [30, "30 hari"], [0, "Semua"]];
const signColor = v => v === null || v === undefined ? "muted" : Math.abs(v) < 0.005 ? "muted" : v > 0 ? "green" : "red";
const dayName = ms => { const d = new Date(ms); return ["Min", "Sen", "Sel", "Rab", "Kam", "Jum", "Sab"][d.getDay()] + " " + d.getDate() + "/" + (d.getMonth() + 1); };
const clock = ms => dayName(ms) + " " + hhmm(ms);
const winText = a => { const n = a.wins + a.losses; return n ? Math.round(a.wins / n * 100) + "%" : "--"; };
const countText = a => `${a.wins} untung · ${a.losses} rugi${a.even ? " · " + a.even + " impas" : ""}`;

async function showProfit(wallet, data) {
  const t = new UITable();
  t.showSeparators = true;
  let p = profitFile(wallet).read(null), busy = null, err = null, days = 7, all = false;
  const row = (cells, height = 50, tap) => {   // [title, subtitle, color, size, weight, right]
    const r = new UITableRow(); r.height = height; r.dismissOnSelect = false;
    for (const [title, sub, color, size, wgt, right] of cells) {
      const c = r.addText(title, sub || undefined);
      c.titleColor = col(color || "text"); c.titleFont = Font.mediumSystemFont(size || 14); c.subtitleColor = col("muted"); c.subtitleFont = Font.systemFont(11); c.widthWeight = wgt || 50;
      if (right) c.rightAligned();
    }
    if (tap) r.onSelect = tap;
    t.addRow(r);
  };
  const title = text => row([[text, "", "faint", 12, 100]], 34);
  function render() {
    t.removeAllRows();
    const ready = p && p.at;
    row([["📊 Profit Ink", busy || (ready ? `dihitung ${clock(p.at)}${data.stale ? " · posisi pakai angka lama" : ""}` : "belum kehitung"), "text", 18, 100]], 60);
    if (err) row([[`Gagal update: ${String(err.message || err).slice(0, 140)}${ready ? ". Yang di bawah hitungan terakhir." : ". Coba lagi."}`, "", "red", 13, 100]], 64);
    const b = new UITableRow(); b.height = 44;
    for (const [n, label] of PERIODS) { const x = b.addButton((days === n ? "● " : "") + label); x.widthWeight = 25; x.onTap = () => { days = n; all = false; render(); }; }
    const re = b.addButton("⟳"); re.widthWeight = 15; re.onTap = () => update();
    t.addRow(b);
    if (ready) body(analyse(p, data, days));
    t.reload();
  }
  function body(a) {
    row([[money(a.real, true), `udah jadi · ${days ? days + " hari terakhir" : "dari awal"}`, signColor(a.real), 22, 50],
      [money(a.openPnl, true), `masih jalan · ${a.open.length} koin${a.left >= 0.005 ? " · sisa token " + money(a.left) : ""}`, signColor(a.openPnl), 16, 50, true]], 62);
    row([[winText(a), "win rate", "text", 16, 22], [countText(a), `rata-rata untung ${money(a.avgWin, true)} · rugi ${money(a.avgLoss, true)}`, "text", 13, 78, true]], 54);
    row([[money(a.fee, true), "dari fee", signColor(a.fee), 15, 33], [money(a.other, true), "harga + swap", signColor(a.other), 15, 34], [money(-a.gas, true), "gas", "muted", 15, 33, true]], 54);
    if (a.skipped) row([[`${a.skipped} transaksi nggak bisa dihitung (campur beberapa koin), jadi totalnya bisa meleset.`, "", "amber", 12, 100]], 50);
    if (a.foreign.length) row([[`${a.foreign.join(", ")}: posisinya nggak dibuka dari wallet ini, jadi nggak ikut dihitung.`, "", "amber", 12, 100]], 50);
    if (!a.closed.length && !a.open.length) return row([["Belum ada trade di Ink.", "", "muted", 14, 100]]);
    if (a.days.length) {
      title("PER HARI");
      const top = Math.max(...a.days.map(d => Math.abs(d.pnl)), 0.01);
      for (const d of a.days.slice(0, 31)) row([[dayName(d.at), `${d.n} trade`, "text", 14, 24], ["▇".repeat(Math.max(1, Math.round(Math.abs(d.pnl) / top * 10))), "", signColor(d.pnl), 12, 44], [money(d.pnl, true), "", signColor(d.pnl), 14, 32, true]], 44);
    }
    if (a.coins.length) {
      title("PER KOIN");
      for (const c of a.coins) row([[c.name, `${c.n} trade · ${c.wins} untung · ${c.losses} rugi`, "text", 14, 60], [money(c.pnl, true), `fee ${money(c.fee)}`, signColor(c.pnl), 14, 40, true]], 48);
    }
    if (a.open.length) {
      title("MASIH JALAN");
      for (const x of a.open) row([[x.name, `sejak ${clock(x.from)} · fee ${money(x.fee)}`, "text", 14, 60], [money(x.profit, true), x.profit === null ? "nilai belum kebaca" : fmtPct(x.profit / x.spent * 100), signColor(x.profit), 14, 40, true]], 48, () => tradeDetail(x));
    }
    if (a.closed.length) {
      title(`RIWAYAT · ${a.closed.length} TRADE`);
      for (const x of a.closed.slice(0, all ? 300 : 10)) row([[x.name, `${clock(x.to)} · ${ageText((x.to - x.from) / 3.6e6)} · modal ${money(x.spent)}`, "text", 14, 62], [money(x.cash, true), fmtPct(x.cash / x.spent * 100, 2), signColor(x.cash), 14, 38, true]], 48, () => tradeDetail(x));
      if (!all && a.closed.length > 10) { const m = new UITableRow(); m.height = 44; const x = m.addButton(`Tampilkan semua ${a.closed.length}`); x.onTap = () => { all = true; render(); }; t.addRow(m); }
    }
    row([["Dihitung dari uang yang beneran keluar dan balik ke wallet, udah dipotong gas. ETH pakai harga waktu transaksi.", "", "faint", 10, 100]], 50);
  }
  async function update() {
    if (busy) return;
    err = null; busy = "ngecek transaksi baru…"; render();
    try { p = await syncProfit(wallet, x => { busy = x; render(); }); }
    catch (e) { err = e; }
    busy = null; render();
  }
  render();
  const shown = t.present(false);
  await update();
  await shown;
}

async function tradeDetail(x) {
  const al = new Alert(), end = x.to || Date.now(), result = x.to ? x.cash : x.profit;
  al.title = `${x.name} · ${money(result, true)}`;
  al.message = [
    `${clock(x.from)} → ${x.to ? clock(x.to) : "masih jalan"} (${ageText((end - x.from) / 3.6e6)})`,
    `modal ${money(x.spent)} · hasil ${money(result, true)}${result === null ? "" : " (" + fmtPct(result / x.spent * 100, 2) + ")"}`,
    `fee ${money(x.fee, true)}`,
    `harga + swap ${money(result === null || x.fee === null ? null : result - x.fee + x.gas, true)}`,
    `gas ${money(-x.gas, true)}`,
    `${x.nfts.length} NFT · ${x.txs.length} transaksi`,
  ].join("\n");
  al.addAction("Transaksi terakhir");
  al.addCancelAction("Tutup");
  if (await al.presentSheet() === 0) Safari.open("https://explorer.inkonchain.com/tx/" + x.txs[x.txs.length - 1].h);
}

// ----------------------------- main -----------------------------------------
// The widget only follows a profit history that the app has built once.
async function weekProfit(wallet, data, sync) {
  let p = profitFile(wallet).read(null);
  if (!p || !p.at) return null;
  if (sync) try { p = await syncProfit(wallet); } catch (e) { }
  try { const a = analyse(p, data, 7); return { real: a.real, win: winText(a), at: p.at, days: a.days }; } catch (e) { return null; }
}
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
      try { const t0 = Date.now(), data = await load(wallet); await notifyChanges(data); w = buildWidget(data, await weekProfit(wallet, data, Date.now() - t0 < 8000)); }
      catch (e) { const old = lastGood(wallet); w = old ? buildWidget(old, await weekProfit(wallet, old, false)) : errorWidget("Ink Portfolio", e); }
    }
    Script.setWidget(w);
  } else {
    if (!wallet) wallet = await askWallet("");
    if (wallet) await showTable(wallet);
  }
  Script.complete();
}

if (!globalThis.__INK_NO_MAIN__) await main();

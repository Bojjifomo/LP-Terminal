// Elysium Terminal web: Uniswap v4 + v3 on Elysium. Entry check, PING, watchlist, ladder zap, portfolio.
// and the wallet's ladders with exits. Talks only to the local server (web.py); nothing here holds a key.
"use strict";

function showFatal(msg) {
  const el = document.getElementById("poolsEmpty");
  if (!el) return;
  el.classList.remove("hidden");
  el.innerHTML = `<span style="color:#ff5a5f">Error di browser: ${String(msg).replace(/[<>&]/g, "")}</span><br>Coba Cmd+Shift+R. Kalau tetap, screenshot ini + Console (Cmd+Option+J).`;
}
window.addEventListener("error", e => showFatal(e.message + (e.filename ? ` (${e.filename.split("/").pop()}:${e.lineno})` : "")));
// A failed background fetch is not fatal: say it quietly instead of replacing the table with an error.
window.addEventListener("unhandledrejection", e => { console.warn(e.reason); try { toast("⚠ " + ((e.reason && e.reason.message) || e.reason)); } catch (x) {} });

const $ = s => document.querySelector(s);
const isPhone = () => window.matchMedia("(max-width: 760px)").matches;
const state = {
  view: "pools", win: "1h", sort: { key: "fees", desc: true }, data: null, sel: null, pf: null, cfg: null,
  wallet: "", loadedAt: 0, unit: "usd", mode: "all", watch: [], notify: false, search: null,
};
const SHARED_PREFS = ["unit", "mode", "win", "sort", "tvl", "filters", "view", "wallet"];
const store = {
  get(k, d) { try { const v = localStorage.getItem("rhterm." + k); return v == null ? d : JSON.parse(v); } catch (e) { return d; } },
  set(k, v) {
    try { localStorage.setItem("rhterm." + k, JSON.stringify(v)); } catch (e) {}
    if (SHARED_PREFS.includes(k)) {
      fetch("/api/prefs", { method: "POST", headers: { "Content-Type": "application/json", "X-ELY-Trade": "1" }, body: JSON.stringify({ [k]: v }) }).catch(() => {});
    }
  },
  async pull() {
    try {
      const p = await (await fetch("/api/prefs")).json();
      for (const k of SHARED_PREFS) if (p[k] !== undefined) localStorage.setItem("rhterm." + k, JSON.stringify(p[k]));
    } catch (e) {}
  },
};

// ---------- formatting ----------
const SUB = "₀₁₂₃₄₅₆₇₈₉";
const tiny = a => {
  const z = Math.floor(-Math.log10(a));
  if (z < 4) return a.toPrecision(3);
  const digits = Math.round(a * Math.pow(10, z + 3)).toString().slice(0, 3);
  return "0.0" + String(z).split("").map(d => SUB[+d]).join("") + digits;
};
const chainId = () => window.__lpChain || "elysium";
const chainMeta = () => window.__lpChainMeta || { name: "Elysium", native: "HYPE", defaultUnit: "usd", dexDesc: "v3+v4" };
const toNum = v => (v == null || v === "" || typeof v === "boolean") ? NaN : Number(v);
const fmtUsd = v => {
  const n = toNum(v);
  if (!isFinite(n)) return "--";
  const a = Math.abs(n), s = n < 0 ? "-" : "";
  if (a >= 1e9) return s + "$" + (a / 1e9).toFixed(2) + "B";
  if (a >= 1e6) return s + "$" + (a / 1e6).toFixed(2) + "M";
  if (a >= 1e3) return s + "$" + (a / 1e3).toFixed(a >= 1e5 ? 1 : 2) + "k";
  if (a >= 1) return s + "$" + a.toFixed(2);
  if (a === 0) return "$0";
  return s + "$" + tiny(a);
};
const fmtEth = v => {
  const n = toNum(v);
  if (!isFinite(n)) return "--";
  const a = Math.abs(n), s = n < 0 ? "-" : "";
  const cid = chainId(), sym = chainMeta().native || "HYPE";
  const numStr = a >= 1e4 ? (a / 1e3).toFixed(1) + "k"
    : a >= 100 ? a.toFixed(1)
    : a >= 1 ? a.toFixed(2)
    : a >= 0.001 ? a.toFixed(3)
    : a === 0 ? "0" : tiny(a);
  return cid === "elysium" ? `${s}H${numStr}` : `${s}${numStr} ${sym}`;
};
const fmtNum = v => {
  const n = toNum(v);
  if (!isFinite(n)) return "--";
  return Math.abs(n) >= 1e6 ? (n / 1e6).toFixed(2) + "M" : Math.abs(n) >= 1e3 ? n.toLocaleString("en-US", { maximumFractionDigits: 0 }) : Math.abs(n) >= 1 ? n.toFixed(2) : n.toPrecision(3);
};
const fmtPct = (v, d = 1, sign = false) => {
  const n = toNum(v);
  if (!isFinite(n)) return "--";
  return (sign && n > 0 ? "+" : "") + n.toFixed(d) + "%";
};
const ethUsd = () => {
  const d = state.data || {}, pf = state.pf || {}, cid = chainId();
  if (cid === "solana") return toNum(d.solUsd || pf.solUsd || d.ethUsd || pf.ethUsd) || null;
  if (cid === "bnb") return toNum(d.bnbUsd || pf.bnbUsd || d.ethUsd || pf.ethUsd) || null;
  return toNum(d.hypeUsd || d.ethUsd || pf.ethUsd) || null;
};
// Every dollar amount goes through mU, so the $ / native switch changes the whole page.
const mU = usd => {
  const n = toNum(usd);
  if (!isFinite(n)) return "--";
  return state.unit === "eth" && ethUsd() ? fmtEth(n / ethUsd()) : fmtUsd(n);
};
// On BNB Chain, market cap and open-position sizing are always read in USD ($), never divided by BNB price.
const mcapFmt = usd => chainId() === "bnb" ? fmtUsd(usd) : mU(usd);
const mAlt = usd => {
  const n = toNum(usd);
  return !isFinite(n) || !ethUsd() ? "" : state.unit === "eth" ? fmtUsd(n) : fmtEth(n / ethUsd());
};
const cls = v => { const n = toNum(v); return !isFinite(n) ? "muted" : n > 0 ? "pos" : n < 0 ? "neg" : "muted"; };
const age = h => {
  const n = toNum(h);
  if (!isFinite(n)) return "--";
  return n < 1 ? Math.round(n * 60) + "m" : n < 48 ? n.toFixed(1) + "h" : (n / 24).toFixed(1) + "d";
};
const short = a => a ? a.slice(0, 6) + "…" + a.slice(-4) : "";
const esc = s => String(s == null ? "" : s).replace(/[&<>"']/g, c => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
const EXPLORER = ({ elysium: "https://elysium.kinetiq.xyz/explorer", rh: "https://explorer.robinhoodchain.com", solana: "https://solscan.io", bnb: "https://bscscan.com", ink: "https://explorer.inkonchain.com", xlayer: "https://www.oklink.com/x-layer" })[window.__lpChain] || "https://elysium.kinetiq.xyz/explorer";
// The market page of a pool. DexScreener does not list X Layer, GeckoTerminal does.
const poolUrl = pool => chainId() === "xlayer" ? `https://www.geckoterminal.com/x-layer/pools/${pool}`
  : `https://dexscreener.com/${({ rh: "robinhood", solana: "solana", bnb: "bsc", ink: "ink" })[window.__lpChain] || "elysium"}/${pool}`;
// Ink and X Layer share one engine: every quote coin is its own balance there, and a hook that leaves liquidity alone is fine.
const inkLike = () => ["ink", "xlayer"].includes(chainId());
const txLink = h => h ? `<a href="${EXPLORER}/tx/${h}" target="_blank" rel="noopener">${h.slice(0, 10)}… ↗</a>` : "";
const qchip = r => {
  const d = typeof r.dex === "string" ? r.dex : (r.dex && typeof r.dex === "object" ? String(r.dex.name || r.dex.id || "") : String(r.dex || ""));
  const lbl = d === "v4" ? "v4" : r.venue === "elysiumswap" ? "ES" : (d.includes("v3") || d.includes("v4") || d.includes("DLMM")) ? d : "uni";
  return `<span class="qchip ${esc(r.quoteSymbol)}">${esc(r.quoteSymbol)}</span>${d ? `<span class="dex">${esc(lbl)}</span>` : ""}`;
};
const HRS = { "5m": 1 / 12, "1h": 1, "6h": 6, "24h": 24 };

// Gate / flag reasons, from the server's terse form to something readable.
function nice(t) {
  let m;
  if ((m = /^lpFee: (.*)% < (.*)%/.exec(t))) return `Fee LP ${m[1]}%: LP nggak dapat apa-apa (min ${m[2]}%)`;
  if ((m = /^lpFee: (.*)% > (.*)%/.exec(t))) return `Fee ${m[1]}%: kemungkinan honeypot (maks ${m[2]}%)`;
  if ((m = /^poolAge: (\d+)m < (\d+)m/.exec(t))) return `Pool baru ${m[1]}m (min ${m[2]}m)`;
  if (/^tvl: unknown/.test(t)) return "TVL belum kebaca (DexScreener belum index)";
  if ((m = /^tvl: (.*) < (.*)/.exec(t))) return `TVL ${m[1]} (min ${m[2]})`;
  if ((m = /^mcap: (.*) < (.*)/.exec(t))) return `Mcap ${m[1]} (min ${m[2]})`;
  if ((m = /^feePace: (.*) < (.*)/.exec(t))) return `Fee pelan: ${m[1]} (min ${m[2]})`;
  if ((m = /^pump1h: (.*) > (.*) \(tunggu dip\)/.exec(t))) return `Harga naik ${m[1]} sejam (maks ${m[2]}): tunggu dip`;
  if ((m = /^pump1h (.*)/.exec(t))) return `Pump 1 jam ${m[1]}`;
  if ((m = /^drop6h (.*)/.exec(t))) return `Turun 6 jam ${m[1]}`;
  if ((m = /^tvl (.*)/.exec(t))) return `Pool tipis: TVL ${m[1]}`;
  if ((m = /^sellers (.*)/.exec(t))) return `Seller dominan: ${m[1]}`;
  if (/^hook pool/.test(t)) return "Pool pakai hook (perilaku custom)";
  if ((m = /^night entry (.*)/.exec(t))) return `Entry malam ${m[1]} WIB`;
  return t;
}

function spark(r, w = 64, h = 22) {
  const c = r.chg || {};
  const legs = [["24h", c["24h"]], ["6h", c["6h"]], ["1h", c["1h"]], ["5m", c["5m"]]];
  const xs = { "24h": 0, "6h": 18 / 24, "1h": 23 / 24, "5m": 1 - 5 / 1440 };
  const pts = legs.filter(l => l[1] != null && l[1] > -100).map(([k, v]) => [xs[k], 1 / (1 + v / 100)]);
  if (pts.length < 2) return "";
  pts.push([1, 1]);
  const ys = pts.map(p => p[1]), lo = Math.min(...ys), hi = Math.max(...ys), span = hi - lo || 1;
  const d = pts.map((p, i) => `${i ? "L" : "M"}${(p[0] * w).toFixed(1)},${(h - 2 - (p[1] - lo) / span * (h - 4)).toFixed(1)}`).join("");
  return `<svg width="${w}" height="${h}" viewBox="0 0 ${w} ${h}"><path d="${d}" fill="none" stroke="${(c["24h"] || 0) >= 0 ? "#3ddc84" : "#ff5a5f"}" stroke-width="1.4"/></svg>`;
}

// ---------- data ----------
async function getJson(url, opt, timeoutMs) {
  const ctl = new AbortController();
  const ms = timeoutMs || 90000;
  const timer = setTimeout(() => ctl.abort(), ms);
  let r;
  try { r = await fetch(url, { ...(opt || {}), signal: ctl.signal }); }
  catch (e) { throw new Error(e.name === "AbortError" ? `${url.split("?")[0]} nggak jawab dalam ${Math.round(ms / 1000)} detik` : e.message); }
  finally { clearTimeout(timer); }
  const j = await r.json();
  if (!r.ok) throw new Error(j.error || r.status);
  return j;
}
function safeRow(r) {
  if (!r || typeof r !== "object") return r;
  const v = (r.verdict && typeof r.verdict === "object") ? r.verdict : {};
  r.verdict = {
    ...v,
    level: String(v.level || "WAIT"),
    score: Number(v.score || 0),
    reasons: Array.isArray(v.reasons) ? v.reasons : [],
    info: Array.isArray(v.info) ? v.info : [],
    gatesFailed: Array.isArray(v.gatesFailed) ? v.gatesFailed : [],
    flags: Array.isArray(v.flags) ? v.flags : [],
  };
  r.vol = (r.vol && typeof r.vol === "object") ? r.vol : {};
  r.fees = (r.fees && typeof r.fees === "object") ? r.fees : {};
  r.feePctDay = (r.feePctDay && typeof r.feePctDay === "object") ? r.feePctDay : {};
  r.swaps = (r.swaps && typeof r.swaps === "object") ? r.swaps : {};
  r.chg = (r.chg && typeof r.chg === "object") ? r.chg : {};
  r.txns = (r.txns && typeof r.txns === "object") ? r.txns : {};
  r.pool = String(r.pool || "");
  r.symbol = String(r.symbol || "?");
  r.quoteSymbol = String(r.quoteSymbol || "");
  return r;
}
async function loadPools(force) {
  try {
    const d = await getJson(`/api/pools${force ? "?force=1" : ""}`);
    d.rows = Array.isArray(d.rows) ? d.rows.map(safeRow) : [];
    const fresh = state.data && d.ping && (d.ping.new || []).length;
    state.data = d;
    state.loadedAt = Date.now();
    if (fresh) {
      const names = d.ping.rows.filter(r => d.ping.new.includes(r.pool)).map(r => r.symbol);
      if (names.length) { toast(`📡 Baru masuk PING: ${names.join(", ")}`); notify("📡 PING baru", names.join(", ")); }
    }
    renderTop();
    renderPools();
    if (state.pf) renderPortfolio();
    const r = state.sel && findRow(state.sel);
    if (r) renderDetail(r, true);
    // the index fills in over the first minutes: poll faster until it has an hour
    if ((d.index || {}).coverageHours < 0.9 || !d.rows.length) setTimeout(() => loadPools(), 20000);
  } catch (e) {
    $("#poolsEmpty").classList.remove("hidden");
    $("#poolsEmpty").textContent = "Gagal ambil pool: " + e.message + " — cek jendela Terminal yang jalanin server.";
  }
}
const findRow = pool => (state.data && state.data.rows.find(x => x.pool === pool)) || (state.search && state.search.rows.find(x => x.pool === pool));
async function runSearch(q) {
  if (!q) { state.search = null; renderPools(); return; }
  $("#searchInfo").classList.remove("hidden");
  $("#searchInfo").innerHTML = `<span class="muted">🔎 Cari "${esc(q)}" di semua pool…</span>`;
  try {
    const res = await getJson(`/api/search?q=${encodeURIComponent(q)}`);
    state.search = { q, rows: (Array.isArray(res.rows) ? res.rows : []).map(safeRow) };
  } catch (e) { state.search = { q, rows: [], error: e.message }; }
  renderPools();
}
async function loadWatch() {
  try { state.watch = (await getJson("/api/watchlist")).rows || []; } catch (e) { state.watch = store.get("watch", []); }
  if (state.data) renderPools();
}
const watched = pool => state.watch.some(w => w.pool === pool);
async function toggleWatch(pool, symbol) {
  const on = !watched(pool);
  state.watch = on ? [...state.watch, { pool, symbol, addedAt: Date.now() / 1000 }] : state.watch.filter(w => w.pool !== pool);
  store.set("watch", state.watch);
  renderPools();
  const r = state.sel === pool && findRow(pool);
  if (r) renderDetail(r, true);
  try { state.watch = (await trade.call("/api/watchlist", { pool, symbol, on })).rows || state.watch; loadPools(true); }
  catch (e) { toast("Watchlist cuma disimpan di browser ini: " + e.message); }
}
const pingOf = pool => state.data && state.data.ping && (state.data.ping.rows || []).find(r => r.pool === pool);

function toast(msg) {
  const t = document.createElement("div");
  t.className = "toast";
  t.textContent = msg;
  document.body.appendChild(t);
  setTimeout(() => t.remove(), 7000);
}
function notify(title, body) {
  if (!state.notify || !("Notification" in window) || Notification.permission !== "granted") return;
  try { new Notification(title, { body }); } catch (e) {}
}

function rowsView() {
  const d = state.data;
  if (!d) return [];
  const qtxt = $("#q").value.trim().toLowerCase();
  const tvlMin = +$("#tvl").value || 0, quote = $("#quote").value;
  const match = r => !qtxt || `${r.symbol} ${r.name} ${r.pool} ${r.token}`.toLowerCase().includes(qtxt);
  if (state.search) return state.search.rows;
  if (state.mode === "ping") {
    return ((d.ping && d.ping.rows) || []).map(p => d.rows.find(r => r.pool === p.pool)).filter(Boolean).filter(match);
  }
  let rows = d.rows.filter(r => {
    if (state.mode === "watch") return watched(r.pool) && match(r);
    if (state.mode === "pass" && !["OPEN", "CAREFUL"].includes(r.verdict.level)) return false;
    if ($("#hideSkip").checked && r.verdict.level === "SKIP") return false;
    if (tvlMin && !((r.tvlUsd || 0) >= tvlMin)) return false;
    if (quote === "HYPE" && r.quoteSymbol !== "HYPE" && r.quoteSymbol !== "WHYPE") return false;
    if (quote === "USDC" && r.quoteSymbol !== "USDC") return false;
    const dex = ($("#dex") && $("#dex").value) || "";
    if (dex === "v4" && r.dex !== "v4") return false;
    if (dex === "v3" && r.dex === "v4") return false;
    return match(r);
  });
  const w = state.win, key = state.sort.key;
  const val = r => key === "fees" ? r.feePctDay[w] : key === "fee1h" ? r.feePctDay["1h"]
    : key === "score" ? ({ OPEN: 3, CAREFUL: 2, WAIT: 1, SKIP: 0 }[r.verdict.level] * 100 + r.verdict.score)
    : key === "symbol" ? (r.symbol || "").toLowerCase() : r[key];
  rows.sort((a, b) => {
    const va = val(a), vb = val(b);
    if (va == null) return 1;
    if (vb == null) return -1;
    const c = va < vb ? -1 : va > vb ? 1 : 0;
    return state.sort.desc ? -c : c;
  });
  return rows;
}

// ---------- render: top ----------
function renderTop() {
  const d = state.data, cid = chainId(), cm = chainMeta();
  const natPx = ethUsd();
  $("#stEth").innerHTML = `${esc(cm.native)} <b>${fmtUsd(natPx)}</b>`;
  if (d) {
    $("#stCap").textContent = `max ${mU(d.maxPositionUsd)} / posisi`;
    const ix = d.index || {};
    const chip = $("#idxChip");
    const lag = ix.lagBlocks != null ? ` · lag ${ix.lagBlocks} blk` : "";
    if (cid === "solana") {
      chip.textContent = `◎ ${ix.pools || (d.rows || []).length} DLMM pool · ${(ix.coverageHours || 24).toFixed(0)}h`;
    } else if (cid === "bnb") {
      chip.textContent = `◈ ${ix.pools || (d.rows || []).length} BSC pool · v3+v4`;
    } else {
      chip.textContent = `⛓ ${ix.pools || 0} pool · v4 ${ix.poolsV4 || 0} · v3 ${ix.poolsV3 || 0} · ${(ix.coverageHours || 0).toFixed(1)}h${lag}`;
    }
    chip.classList.toggle("err", !!ix.error || ix.phase === "backfill");
    chip.title = ix.error ? `Index error: ${ix.error}` : `Head ${ix.head || "?"} / chain ${ix.chainHead || "?"} · retry ${ix.retries || 0}. Klik = refresh.`;
    const line = $("#idxLine");
    line.textContent = `Index: ${ix.phase || "?"} · head ${ix.head || "?"} / ${ix.chainHead || "?"} · histori ${(ix.coverageHours || 0).toFixed(1)} jam`
      + ` · retry ${ix.retries || 0}${ix.error ? " · " + ix.error : ""}`;
    line.classList.toggle("bad", !!ix.error);
    const rpc = d.rpc || {};
    const rpcEl = $("#rpcLine");
    if (rpcEl) rpcEl.textContent = `RPC hari ini (UTC): publik ${rpc.public || 0} · Alchemy ${rpc.alchemy || 0}/${rpc.alchemyCap || 0}`
      + ` · dilewati karena cap ${rpc.skipped || 0} · error ${rpc.errors || 0}`;
  }
  const pf = state.pf;
  if (pf && !pf.error) {
    $("#stNet").innerHTML = `posisi <b>${mU(pf.valueUsd)}</b>`;
    $("#stFees").innerHTML = `fees unclaimed <b>${mU(pf.feesUsd)}</b>`;
    $("#stWallet").innerHTML = `wallet <b>${mU(pf.walletUsd)}</b>`;
    $("#posCount").textContent = (pf.rows || []).length;
    $("#posCount").classList.toggle("hidden", !(pf.rows || []).length);
  }
  tickAge();
}
function tickAge() {
  if (!state.loadedAt) return;
  const s = Math.round((Date.now() - state.loadedAt) / 1000);
  const el = $("#stAge");
  el.textContent = "● " + (s < 60 ? s + "s ago" : Math.round(s / 60) + "m ago");
  el.classList.toggle("stale", s > 300);
}

// ---------- render: pools ----------
const posCfg = () => (state.cfg && state.cfg.cfg && state.cfg.cfg.position) || {};
const ladderLabel = () => { const p = posCfg(); return `${p.ladderSlices || 5} slice ${p.rangeTopPct ? "−" + p.rangeTopPct + "% " : ""}→ ${p.rangeBottomPct || -60}%`; };
function renderPingInfo() {
  const el = $("#pingInfo"), p = state.data && state.data.ping;
  el.classList.toggle("hidden", state.mode !== "ping" || !!state.search);
  $("#nPing").textContent = p && p.rows ? p.rows.length : "";
  $("#nWatch").textContent = state.watch.length || "";
  if (state.mode !== "ping" || !p) return;
  el.innerHTML = `<span>📡 ${esc(p.filter || "")} · ${p.total} lolos</span><span class="spacer"></span><span class="muted">dihitung ulang tiap refresh, 0 request tambahan</span>`;
}
function renderSearchInfo() {
  const el = $("#searchInfo"), s = state.search;
  el.classList.toggle("hidden", !s);
  if (!s) return;
  el.innerHTML = `<span class="muted">🔎 <b>${esc(s.q)}</b>: ${s.rows.length} pool ${esc(chainMeta().dexDesc || "")}${s.error ? ` · <span class="neg">${esc(s.error)}</span>` : ""} · semua pool, tanpa filter TVL</span>
    <span class="spacer"></span><button class="btn" id="clearSearch">✕ balik ke daftar</button>`;
  $("#clearSearch").onclick = () => { $("#q").value = ""; runSearch(""); };
}
function renderPools() {
  const rows = rowsView(), w = state.win, d = state.data;
  renderPingInfo();
  renderSearchInfo();
  $("#count").textContent = state.search ? "" : `${rows.length} dari ${d.rows.length} pool`;
  $("#poolsEmpty").classList.toggle("hidden", rows.length > 0);
  const ix0 = d.index || {};
  if (!rows.length) $("#poolsEmpty").textContent = state.search ? "Nggak ada pool USDC/HYPE (v3/v4) buat itu."
    : state.mode === "watch" ? "Belum ada pool di watchlist: klik ☆ di pool yang mau lu mainin."
    : state.mode === "ping" ? "Nggak ada pool yang lolos filter PING sekarang (atur di ⚙)."
    : ix0.error ? "Index error: " + ix0.error
    : !d.rows.length ? "Index swap masih baca chain… pool nambah sendiri, jangan di-refresh berkali-kali." : "Nggak ada pool yang cocok sama filter.";
  document.querySelectorAll("#pools th").forEach(th => {
    const on = state.mode !== "ping" && !state.search && th.dataset.sort === state.sort.key;
    th.classList.toggle("sorted", on);
    if (on) th.dataset.dir = state.sort.desc ? "desc" : "asc";
  });
  document.querySelectorAll("#pools th .wl").forEach(x => { x.textContent = w.toUpperCase(); });
  const size = d.sizeUsd, cards = [];
  const fresh = new Set((d.ping && d.ping.new) || []);
  $("#pools tbody").innerHTML = rows.map(r => {
    const v = r.verdict || {}, pg = pingOf(r.pool);
    const reasons = [...(v.reasons || []).filter(x => !x.ok), ...(v.info || [])].slice(0, 2).map(x => nice(x.text)).join(" · ") || ((v.gatesFailed || []).length ? "" : "gates pass");
    const fee1hPct = r.tvlUsd && r.fees["1h"] != null ? r.fees["1h"] / r.tvlUsd * 100 : null;
    const icon = localIcon(r.icon) ? `<img src="${esc(r.icon)}" alt="" loading="lazy">` : `<span class="ph"></span>`;
    const rank = (pg ? `<span class="rank ${fresh.has(r.pool) ? "new" : ""}" title="PING #${pg.rank}">📡#${pg.rank}</span>` : "")
      + (r.clone ? `<span class="rank clone" title="Kloningan: ${r.clone.others} token lain pakai simbol ini${r.clone.original ? ", yang paling tua " + esc(r.clone.original) : ""}">🧬</span>` : "");
    const star = `<button class="star ${watched(r.pool) ? "on" : ""}" data-star="${r.pool}" title="watchlist">${watched(r.pool) ? "★" : "☆"}</button>`;
    const sub = `${r.lpFeePct}%${r.dynamicFee ? " dyn" : ""} · ${age(r.ageHours)} · <span class="${cls(r.chg["24h"])}">${fmtPct(r.chg["24h"], 0, true)} 24h</span>${r.traders1h ? " · " + r.traders1h + " trader" : ""}${r.feeApr ? " · APR " + fmtPct(r.feeApr, 0) : ""}`;
    const zapAmt = u => (chainId() === "solana" && ethUsd()) ? fmtEth(u / ethUsd()) : chainId() === "bnb" ? fmtUsd(u) : mU(u);
    const zap = `<div class="zap"><button data-zap="${size / 2}">⚡${zapAmt(size / 2)}</button><button data-zap="${size}">⚡${zapAmt(size)}</button><button class="edit" data-zap="ask">✏️</button></div>`;
    cards.push(`<div class="pcard ${r.pool === state.sel ? "sel" : ""}" data-pool="${r.pool}">
      <div class="pc1">${star}${icon}<b class="psym">${esc(r.symbol)}</b>${qchip(r)}${rank}<span class="spacer"></span><span class="badge ${v.level}">${v.level}</span></div>
      <div class="pc2"><span class="col-tvl"><small>TVL</small>${mU(r.tvlUsd)}</span><span class="col-fees"><small>fee ${w}</small><b class="pos">${fmtPct(r.feePctDay[w], 1)}</b>/hr</span>
        <span class="col-fee1h"><small>1 jam</small>${fmtPct(fee1hPct, 2)}</span><span class="col-mcap"><small>mcap</small>${mcapFmt(r.mcapUsd)}</span></div>
      <div class="pc3">${sub}</div>
      ${reasons ? `<div class="pc3 muted">${esc(reasons)}</div>` : ""}${zap}</div>`);
    return `<tr data-pool="${r.pool}" class="${r.pool === state.sel ? "sel" : ""}">
      <td><span class="sym">${star}${icon}${esc(r.symbol)}${qchip(r)}${rank}</span><span class="sub">${sub} · …${r.pool.slice(-6)}</span></td>
      <td class="r col-tvl"><span class="big">${mU(r.tvlUsd)}</span><span class="sub">vol ${mU(r.vol[w])}</span></td>
      <td class="r col-fees"><span class="big pos">${mU(r.fees[w])}</span><span class="sub">${fmtPct(r.feePctDay[w], 2)}/hari</span></td>
      <td class="r col-fee1h"><span class="big pos">${fmtPct(fee1hPct, 2)}</span><span class="sub">${mU(r.fees["1h"])} · ${r.swaps["1h"] ?? "--"} swap</span></td>
      <td class="r col-mcap"><span class="big">${mcapFmt(r.mcapUsd)}</span><span class="sub">${spark(r)} <span class="${cls(r.chg["24h"])}">${fmtPct(r.chg["24h"], 0, true)}</span></span></td>
      <td class="col-score"><span class="badge ${v.level}">● ${v.level} ${v.score > 0 ? "+" : ""}${v.score}</span><span class="reasons">${esc(reasons)}</span></td>
      <td>${zap}</td></tr>`;
  }).join("");
  $("#poolCards").innerHTML = cards.join("");
}

// ---------- render: detail ----------
function renderDetail(r, keepChart) {
  state.sel = r.pool;
  document.querySelectorAll("#pools tr, .pcard").forEach(tr => tr.classList.toggle("sel", tr.dataset.pool === r.pool));
  if (!keepChart && isPhone()) document.body.classList.add("sheet");
  const v = r.verdict || {}, size = state.data.sizeUsd;
  const label = { OPEN: "Semua gate lolos, nggak ada flag.", CAREFUL: "Gate lolos, tapi ada flag: cek dulu.",
    WAIT: "Belum: ada gate yang belum lolos (bisa berubah).", SKIP: "Skip: fee LP 0% / hook, atau fee tier honeypot." }[v.level] || "";
  const li = [...(v.reasons || []).map(x => `<li class="${x.ok ? "" : x.flag ? "flag" : "bad"}">${esc(nice(x.text))}</li>`),
    ...(v.info || []).map(x => `<li class="info ${x.ok ? "" : "bad"}">${esc(x.text)}</li>`)].join("");
  const old = keepChart ? $("#detail .chart") : null;
  const pg = pingOf(r.pool);
  const tx = r.txns && r.txns.h1 ? `${r.txns.h1.buys} buy / ${r.txns.h1.sells} sell (1 jam)` : "";
  const detZap = u => (chainId() === "solana" && ethUsd()) ? fmtEth(u / ethUsd()) : chainId() === "bnb" ? fmtUsd(u) : mU(u);
  $("#detail").innerHTML = `
    <div class="sheetbar"><button class="btn" data-closesheet>✕ Tutup</button><span class="spacer"></span><b>${esc(r.symbol)}</b></div>
    <div class="dh"><button class="star ${watched(r.pool) ? "on" : ""}" data-star="${r.pool}" title="watchlist">${watched(r.pool) ? "★" : "☆"}</button>
      <span class="sym">${localIcon(r.icon) ? `<img src="${esc(r.icon)}" alt="">` : ""}<span class="name">${esc(r.symbol)}</span>${qchip(r)}</span>
      <span class="muted">fee ${r.lpFeePct}%${r.dynamicFee ? " (dinamis)" : ""} · spacing ${r.tickSpacing}</span>
      <span class="addr" title="copy CA token" data-copy="${r.token}">CA ${short(r.token)} ⧉</span>
      <span class="spacer"></span>
      <a href="${poolUrl(r.pool)}" target="_blank" rel="noopener">dex ↗</a>
      <a href="${EXPLORER}/token/${r.token}" target="_blank" rel="noopener">explorer ↗</a></div>
    <div class="stats">
      <div><label class="muted">harga</label><b>${mcapFmt(r.priceUsd)}</b><span class="${cls(r.chg["1h"])}">${fmtPct(r.chg["1h"], 1, true)} 1j</span></div>
      <div><label class="muted">mcap</label><b>${mcapFmt(r.mcapUsd)}</b><span class="${cls(r.chg["24h"])}">${fmtPct(r.chg["24h"], 0, true)} 24j</span></div>
      <div><label class="muted">TVL</label><b>${mU(r.tvlUsd)}</b><span class="muted">umur ${age(r.ageHours)}</span></div>
      <div><label class="muted">fee / hari (1j)</label><b class="pos">${fmtPct(r.feePctDay["1h"], 2)}</b><span class="muted">APR ${fmtPct(r.feeApr, 0)} · 24j ${fmtPct(r.feePctDay["24h"], 2)}</span></div>
    </div>
    <div class="vbox ${v.level}"><span class="lv">${v.level}</span>${label} <span class="muted">skor ${v.score > 0 ? "+" : ""}${v.score}</span></div>
    <ul class="rs">${li}</ul>
    <div class="pinfo">Fee ${mU(r.fees["5m"])} / 5m · ${mU(r.fees["1h"])} / jam · ${mU(r.fees["24h"])} / 24j · ${r.swaps["1h"] ?? "--"} swap 1 jam · ${r.traders1h || 0} trader${tx ? " · " + tx : ""}${r.hookName ? " · hook " + esc(r.hookName) : (r.hooks && r.hooks !== "0x0000000000000000000000000000000000000000" ? " · hook " + short(r.hooks) : "")}${r.sizeVsTvlPct != null ? ` · size ${r.sizeVsTvlPct}% dari TVL` : ""}</div>
    ${pg ? `<div class="pinfo">📡 <b>PING #${pg.rank}</b></div>` : ""}
    <div class="zapbig">
      <button data-zap="${size / 2}">⚡ ${detZap(size / 2)} · ${ladderLabel()}</button>
      <button data-zap="${size}">⚡ ${detZap(size)} · ${ladderLabel()}</button>
      <button class="edit" data-zap="ask">✏️ custom</button>
      ${((r.hooks && r.hooks !== "0x0000000000000000000000000000000000000000") || r.dynamicFee) && (!inkLike() || r.lpBlocked) ? "" : `<button class="edit" data-tightopen="${r.pool}" title="Range sempit dua sisi di sekitar harga sekarang: sebagian quote ditukar ke token saat buka">🎯 tight</button>`}
    </div>
    <div class="note">Zap = ladder ${esc(r.quoteSymbol)}-only (slice sama lebar, isi 1:2:…:n, paling dalam paling gede). v4 lewat PositionManager, v3 lewat NFT multicall. Key cuma di executor.
      Disimulasikan dulu sebelum dikirim. Ubah bentuk default di ⚙. Gate & flag ini nilai awal, bukan hasil backtest: atur sesuai pengalaman lu.</div>
    <div class="chart" id="miniChart"><div class="empty">Chart dari index…</div></div>
    <div class="dsec"><div class="dsech"><b>🔎 Narasi &amp; Cek Rug</b><span class="spacer"></span>
      <button class="btn mini" id="narrBtn">🔎 Riset &amp; cek rug</button><button class="btn mini" id="narrForce" title="Cari ulang (abaikan cache 6 jam)">↻</button></div>
      <div id="narrBox"><span class="muted">…</span></div>
      <div class="muted">Dari DexScreener, GeckoTerminal, GoPlus/RugCheck &amp; Google News, tanpa AI. Konteks risiko, bukan jaminan aman.</div></div>
    <div class="dsec"><div class="dsech"><b>LP tape</b> <span class="muted">siapa nambah / narik likuiditas</span><span class="spacer"></span>
      <button class="btn mini" id="tapeWalletsBtn" title="Smart Wallet Finder untuk chain ini">🏆 Smart LPs</button>
      <button class="btn mini" id="tapeBtn">${store.get("tapeAuto", false) ? "↻" : "▸ tampilkan"}</button></div><div id="tapeBox"></div></div>`;
  if (old) $("#detail .chart").replaceWith(old);
  else loadSeries(r.pool);
  window.PayoffSim?.mount(r);
  loadNarrative(r);
  $("#narrBtn").onclick = () => runNarrative(r, false);
  $("#narrForce").onclick = () => runNarrative(r, true);
  if ($("#tapeWalletsBtn")) $("#tapeWalletsBtn").onclick = () => openWallets(r.pool);
  $("#tapeBtn").onclick = () => { store.set("tapeAuto", true); $("#tapeBtn").textContent = "↻"; loadTape(r); };
  if (store.get("tapeAuto", false) && !keepChart) loadTape(r);
}

let chartSeq = 0;
function sparkChart(pts) {
  const priced = pts.filter(p => p.px != null);
  if (priced.length < 2) return `<div class="empty">Belum cukup history di index buat chart ini.</div>`;
  const w = 640, h = 160, pad = 8;
  const t0 = pts[0].t, t1 = pts[pts.length - 1].t || t0 + 1;
  const X = t => pad + (t - t0) / (t1 - t0 || 1) * (w - pad * 2);
  const pxs = priced.map(p => p.px);
  const lo = Math.min(...pxs), hi = Math.max(...pxs), span = hi - lo || 1e-9;
  const Y = px => h - pad - (px - lo) / span * (h - pad * 2 - 28);
  const vmax = Math.max(...pts.map(p => p.vol || 0)) || 1;
  const bars = pts.map(p => `<rect class="vbar" x="${X(p.t).toFixed(1)}" y="${(h - 4 - (p.vol || 0) / vmax * 36).toFixed(1)}" width="3" height="${((p.vol || 0) / vmax * 36).toFixed(1)}"></rect>`).join("");
  const d = priced.map((p, i) => `${i ? "L" : "M"}${X(p.t).toFixed(1)},${Y(p.px).toFixed(1)}`).join("");
  const up = priced[priced.length - 1].px >= priced[0].px;
  return `<svg viewBox="0 0 ${w} ${h}" role="img" aria-label="harga dan volume dari index">${bars}<path d="${d}" fill="none" stroke="${up ? "#3ddc84" : "#ff5a5f"}" stroke-width="1.6"></path></svg><div class="muted" style="padding:4px 10px 8px">Harga relatif + volume quote, dari bucket 5 menit yang sudah di index. Bukan chart DexScreener, 0 request RPC.</div>`;
}
async function loadSeries(pool) {
  const seq = ++chartSeq;
  const box = $("#miniChart");
  if (!box) return;
  try {
    const d = await getJson(`/api/series?pool=${encodeURIComponent(pool)}`, null, 15000);
    if (seq !== chartSeq || !$("#miniChart")) return;
    $("#miniChart").innerHTML = sparkChart(d.points || []);
  } catch (e) {
    if (seq === chartSeq && $("#miniChart")) $("#miniChart").innerHTML = `<div class="empty">Chart gagal: ${esc(e.message)}</div>`;
  }
}

// ---------- trading ----------
const trade = {
  info: null, pin: null,
  ready() { return !!(this.info && this.info.enabled && (this.info.local || this.info.pin)); },
  why() {
    const t = this.info || {};
    if (!t.enabled) return t.error ? `Key error: ${t.error}` : `Read-only: isi private key ${(window.__lpChain || "elysium").toUpperCase()} di LP-Terminal/.env`;
    if (!t.local && !t.pin) return "Trading cuma dari Mac yang jalanin server (atau set LP_WEB_PIN di .env buat dari HP)";
    return "";
  },
  async call(url, body, summary="") {
    if (this.info && this.info.pin && !this.info.local && !this.pin) {
      const p = prompt("PIN trading (LP_WEB_PIN):");
      if (!p) throw new Error("dibatalin");
      this.pin = p;
    }
    const isLongTrade = url.startsWith("/api/trade/");
    if (isLongTrade) {
      if (desk.submitting) throw Error("Eksekusi lain sedang berjalan");
      desk.submitting=true;
    }
    try {
      if (isLongTrade) {
        const latest=await syncDesk();
        if (!latest || latest.practice!==this.info?.practice) throw Error("Mode berubah. Refresh terminal.");
        if (locked()) throw Error(locked());
        if (!latest.practice) await confirmLive(url.split("/").pop(),body,summary);
      }
      const payload = Object.assign({}, body, { pin: this.pin }, isLongTrade ?
        { async:true, expectedPractice:this.info.practice } : {});
      const init = await getJson(url, { method: "POST", headers: { "Content-Type": "application/json", "X-LP-Trade": "1" },
        body: JSON.stringify(payload) }, isLongTrade ? 30000 : 900000);
      if (!init || !init.pending || !init.jobId) return init;
      const deadline = Date.now() + 900000;
      let netErrs = 0;
      while (Date.now() < deadline) {
        await new Promise(r => setTimeout(r, 1500));
        try {
          const st = await getJson(`/api/trade/job?id=${encodeURIComponent(init.jobId)}`, null, 15000);
          netErrs = 0;
          if (!st || !st.pending) return st;
        } catch (pe) {
          netErrs += 1;
          if (netErrs >= 12) {
            throw new Error("Koneksi terputus saat menunggu hasil. Transaksi tetap jalan di server — cek tab Activity & refresh portfolio.");
          }
          await new Promise(r => setTimeout(r, 1000));
        }
      }
      throw new Error("Menunggu hasil terlalu lama (>15 menit). Cek tab Activity & refresh portfolio.");
    } catch (e) {
      if (/PIN/.test(e.message)) this.pin = null;
      throw e;
    } finally {
      if (isLongTrade) {desk.submitting=false; syncDesk();}
    }
  },
};
const practice = () => !!(trade.info && trade.info.practice);
function paintWallet() {
  const b = $("#keyBtn"), t = trade.info || {};
  b.classList.toggle("on", trade.ready());
  b.textContent = t.enabled ? `🔑 ${short(t.wallet)}${trade.ready() ? "" : " · read-only"}` : "🔒 read-only";
  b.title = trade.ready() ? `Trading wallet ${t.wallet}${t.pin ? " (PIN aktif)" : ""}` : trade.why();
  const live = !!(t.practice === false);
  const chip = $("#practiceChip");
  chip.classList.toggle("hidden", false);
  chip.classList.toggle("live", live);
  chip.textContent = live ? "LIVE" : "PRACTICE";
  const bar = $("#practiceBar");
  if (bar) {
    bar.classList.toggle("live", live);
    bar.textContent = typeof t.practice!=="boolean" ? "MODE UNKNOWN" : live ? "LIVE REAL MONEY" : "PRACTICE MODE";
  }
}
const post = (url, body) => getJson(url, { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body) });
const stepsHtml = s => (s.steps || []).map(x => `${esc(x.step || x.label || "tx")}: ${x.hash ? "✓ " + txLink(x.hash) : x.simulated ? "✓ simulasi lolos" : x.planned ? "direncanakan (butuh hasil langkah sebelumnya)" : x.needed ? "perlu approve dulu" : x.received != null ? "✓" : "–"}`).join("<br>");
const practiceNote = s => s.practice || s.dryRun ? `<br><span class="warn">PRACTICE MODE: cuma simulasi, nggak ada yang dikirim.</span>${s.note ? " " + esc(s.note) : ""}` : "";

// Wallet balance of the pool's quote, so a ladder the wallet cannot pay for is caught before the click.
async function quoteFunds(r) {
  let b;
  try { b = await getJson("/api/balances", null, 15000); } catch (e) { return null; }
  if (!b || !b.ok) return null;
  const gas = b.gasReserveHype || 0.01;
  const isStable = ["USDC", "USDT", "USDG", "USDT0"].includes(r.quoteSymbol);
  let have;
  if (b.byQuote) have = b.byQuote[r.quoteSymbol] ?? null;       // Ink, X Layer: every quote is its own balance
  else if (isStable) have = b.usdc;
  else if (r.quoteSymbol === "WHYPE" || r.quoteSymbol === "WBNB") have = (b.whype || 0) + Math.max(0, (b.hype || 0) - gas);   // v3 WHYPE/WBNB pools take native gas token too
  else have = Math.max(0, (b.hype || 0) - gas);
  const px = isStable ? 1 : (r.quoteUsd || ethUsd());
  return have == null ? null : { have, sym: r.quoteSymbol === "WHYPE" ? "HYPE/WHYPE" : r.quoteSymbol === "WBNB" ? "BNB/WBNB" : r.quoteSymbol, usd: px ? have * px : null, px };
}
const fundsLine = (f, sz) => {
  if (!f) return "";
  const need = f.px ? sz / f.px : null, ok = need == null || f.have + 1e-9 >= need;
  return `<div class="${ok ? "muted" : "neg"}">${ok ? "✓" : "⛔"} saldo ${f.sym} ${f.have.toPrecision(5)}${f.usd != null ? ` (${fmtUsd(f.usd)})` : ""}${need != null ? ` · ladder ini butuh ${need.toPrecision(5)} ${f.sym}` : ""}${ok ? "" : ` · kurang: isi ${f.sym} dulu${f.sym === "USDC" || inkLike() ? "" : " atau pilih pool USDC"}`}</div>`;
};
async function quickZap(r, size) {
  if (!trade.ready()) { alert(trade.why()); return; }
  const f = await quoteFunds(r);
  if (f && f.px && f.have + 1e-9 < size / f.px) {
    alert(`Saldo ${f.sym} kurang buat ladder ${fmtUsd(size)} di ${r.symbol}/${r.quoteSymbol}.\nWallet: ${f.have.toPrecision(5)} ${f.sym}${f.usd != null ? " (" + fmtUsd(f.usd) + ")" : ""}, butuh ${(size / f.px).toPrecision(5)} ${f.sym}.`);
    return;
  }
  const verb = practice() ? "Simulasi" : "KIRIM BENERAN";
  if (practice() && !confirm(`${verb}: ladder ${r.symbol}/${r.quoteSymbol} ${fmtUsd(size)}\n${practice() ? "Practice: eth_call, tidak ada yang dikirim." : "Ini transaksi mainnet."}`)) return;
  if (practice()) toast("Simulasi ladder…");
  try {
    const s = await trade.call("/api/trade/open", { pool: r.pool, symbol: r.symbol, usd: size, override: false });
    toast(s.ok ? (s.dryRun ? `✓ Simulasi ${r.symbol} lolos` : `✓ Ladder ${r.symbol} kebuka`) : `✗ ${s.error || "gagal"}`);
    if (!s.ok) alert(s.error || "gagal");
  } catch (e) { if (e.message !== "Dibatalkan") { toast("✗ " + e.message); alert(e.message); } }
}
// What the executor really opened, next to what was asked. A pool's grid moves it a little; more than 5 points is said out loud.
function openedRange(s, asked) {
  const end = Math.abs(Number(s.plan?.realEnd));
  if (!(end > 0)) return "";
  return Math.abs(end - asked) > 5 ? ` <b class="neg">Range yang kebuka sampai −${end.toFixed(1)}%, padahal lu minta −${asked}%.</b>` : ` Range sampai −${end.toFixed(1)}%.`;
}
// Ready-made auto rules for the open form. Always starts off: a rule is only there when picked for this position.
const presetsOf = () => state.pf?.presets || state.cfg?.presets || {};
const autoPick = id => `<label class="auto-pick">Auto buat posisi ini <select id="${id}"><option value="">mati</option>${Object.entries(presetsOf())
  .filter(([k]) => k !== "clear").map(([k, v]) => `<option value="${esc(k)}">${esc(v)}</option>`).join("")}</select></label>`;
const ruleSaid = s => s.ruleArmed ? " Auto kepasang begitu posisinya kebaca." : s.ruleError ? ` <b class="neg">${esc(s.ruleError)}</b>` : "";
// The Wire's market mood. Information only, and nothing at all when The Wire is not running.
async function wireLine(sel) {
  let w = null;
  try { w = (await getJson("/api/wire", null, 6000)).signal; } catch (e) { /* the form works without it */ }
  const el = $(sel);
  if (!el || !w) return;
  const names = l => l.map(s => `${s.name} ${s.pct > 0 ? "+" : ""}${s.pct}%`).join(", ");
  el.innerHTML = `<b class="${w.key === "defensive" ? "neg" : w.key === "cautious" ? "warn" : ""}">Pasar: ${esc(w.label || "belum kebaca")}.</b> ${esc(w.headline)}
    ${w.best.length ? ` Sektor kuat: ${esc(names(w.best))}.` : ""}${w.worst.length ? ` Lemah: ${esc(names(w.worst))}.` : ""} <small>The Wire${w.ageMin != null ? `, ${w.ageMin} menit lalu` : ""}</small>`;
  el.classList.remove("hidden");
}
function openZap(r, size) {
  $("#modalCard").classList.remove("wide");
  const d = state.data, maxUsd = d.maxPositionUsd, pos = posCfg();
  const exec = state.cfg && state.cfg.executor;
  const solPx = (chainId() === "solana" && r.quoteSymbol === "SOL") ? ethUsd() : null;
  const isSolZap = !!(solPx && solPx > 0);
  const initInput = isSolZap ? +(size / solPx).toFixed(3) : +size.toFixed(2);
  $("#modalCard").innerHTML = `
    <h3>⚡ Zap ${esc(r.symbol)} ${qchip(r)} <span class="muted">fee ${r.lpFeePct}% · ladder ${esc(r.quoteSymbol)}-only</span></h3>
    <div class="acts">
      <label>${isSolZap ? "SOL" : "$"} <input id="zSize" value="${initInput}"></label>
      <label>slices <input id="zSlices" value="${pos.ladderSlices || 5}" style="width:50px"></label>
      <label>mulai −% <input id="zTop" value="${pos.rangeTopPct || 0}" style="width:50px"></label>
      <label>bottom −% <input id="zBottom" value="${Math.abs(pos.rangeBottomPct || 60)}" style="width:55px"></label>
      <span class="muted" id="zAlt"></span>
    </div>
    <div id="zBody" style="margin-top:10px"></div>
    <div id="zFunds"></div>
    <div id="zLadder" class="muted">Plan ladder…</div>
    <div id="zBench" class="rb"></div>
    ${autoPick("zAuto")}<p id="zWire" class="muted wire-line hidden"></p>
    <div class="acts">
      <button class="btn go" id="zOpen" ${trade.ready() ? "" : "disabled"} title="${esc(trade.why())}">${trade.ready() ? (practice() ? "🧪 Simulasi ladder" : "⚡ Buka ladder") : "🔒 " + esc(trade.why())}</button>
      <a class="btn" href="${poolUrl(r.pool)}" target="_blank" rel="noopener">${chainId() === "xlayer" ? "GeckoTerminal" : "DexScreener"} ↗</a>
      <button class="btn" id="zSkip">Log: skip</button>
      <span class="spacer"></span><button class="btn" id="zClose">Tutup</button>
    </div><div class="res" id="zMsg">${exec ? `⚠ Executor: ${esc(exec)}` : ""}</div>`;
  $("#modal").classList.remove("hidden");
  let cur = null, planTimer = null, planSeq = 0, funds = null, early = false, said = false;
  const draw = () => {
    const rawSz = parseFloat($("#zSize").value) || 0;
    const sz = isSolZap ? rawSz * solPx : rawSz;
    const bottom = parseFloat($("#zBottom").value) || 60;
    const top = parseFloat($("#zTop").value) || 0, slices = parseInt($("#zSlices").value, 10) || 5;
    $("#zAlt").textContent = isSolZap ? `≈ ${fmtUsd(sz)}` : (["USDC", "USDT", "USDG", "USDT0"].includes(r.quoteSymbol) ? r.quoteSymbol : (ethUsd() ? `≈ ${fmtEth(sz / ethUsd())}` : (r.quoteSymbol || "")));
    const sizePct = r.tvlUsd ? sz / r.tvlUsd * 100 : null;
    const gateFails = ((r.verdict && r.verdict.gatesFailed) || []).map(nice);
    const warn = [];
    if (sz > maxUsd + 1e-9) warn.push(`⛔ ${fmtUsd(sz)} di atas cap loss budget ${fmtUsd(maxUsd)}`);
    if (sizePct != null && sizePct > 25) warn.push(`⚠ Size ${sizePct.toFixed(0)}% dari TVL pool: lu bakal jadi bagian besar likuiditasnya`);
    if (bottom <= top) warn.push("⛔ bottom harus lebih dalam dari mulai");
    const flags = ((r.verdict && r.verdict.flags) || []).map(f => "⚠ " + nice(f));
    $("#zBody").innerHTML = `<div class="vbox ${gateFails.length ? "WAIT" : flags.length ? "CAREFUL" : "OPEN"}" style="margin:0 0 10px">
        <span class="lv">${gateFails.length ? "GATE ✗" : flags.length ? "CAREFUL" : "OPEN"}</span>
        ${gateFails.length ? esc(gateFails.join(" · ")) : `Gate lolos · ${fmtPct(sizePct, 2)} dari TVL`}</div>
      ${[...warn, ...flags].map(x => `<div class="warn">${esc(x)}</div>`).join("")}`;
    cur = { sz, rawSz, bottom, top, slices, gateFails, flags, over: sz > maxUsd + 1e-9 };
    if (trade.ready()) $("#zOpen").textContent = `${practice() ? "🧪 Simulasi ladder" : "⚡ Buka ladder"} · ${rangeWords(top, bottom)}`;
    paintFunds();
    RangeBench.ask(cur);
    early = false; say(""); planSeq++;           // a late answer for the old numbers is ignored
    clearTimeout(planTimer);
    planTimer = setTimeout(loadPlan, 350);
  };
  // One click is enough: clicked before the range is ready, it goes on to the confirmation by itself once the table is in.
  // Editing the form cancels that. Nothing is sent without the confirmation.
  const say = text => { if (said || text) $("#zMsg").textContent = text; said = !!text; };
  const planDone = ok => {
    const go = early;
    early = false;
    if (ok) say(""); else if (go) say("Range gagal dihitung. Belum ada yang dikirim. Klik lagi buat coba ulang.");
    if (ok && go) $("#zOpen").click();
  };
  async function loadPlan() {
    const seq = ++planSeq;
    if (!$("#zLadder")) return;                  // another dialog replaced this form
    $("#zLadder").innerHTML = '<span class="muted">Plan ladder (baca harga pool dari chain)…</span>';
    const planBody = { pool: r.pool, usd: cur.sz, slices: cur.slices, top: cur.top, bottom: cur.bottom };
    if (isSolZap) planBody.sol = cur.rawSz;
    const p = await post("/api/ladder/plan", planBody).catch(e => ({ ok: false, error: e.message }));
    if (seq !== planSeq || !$("#zLadder")) return;
    if (!p.ok) { $("#zLadder").innerHTML = `<span class="neg">${esc(p.error || "plan gagal")}</span>`; cur.plan = null; planDone(false); return; }
    const pl = isSolZap ? solanaPreview(p.plan) : p.plan;
    if (!pl?.slices?.length) {
      $("#zLadder").textContent="Rincian ladder belum tersedia. Refresh harga.";
      planDone(false);
      return;
    }
    const mx = Math.max(...pl.slices.map(s => s.amount));
    const unit = pl.quoteSymbol || r.quoteSymbol || "quote";
    const isBnb = chainId() === "bnb";
    cur.plan = pl;
    $("#zLadder").innerHTML = `<div class="muted">${pl.slices.length} slice · harga → −${pl.realEnd.toFixed(1)}% · total ${isBnb ? `${fmtUsd(cur.sz)} (${pl.total.toPrecision(6)} ${unit})` : `${pl.total.toPrecision(6)} ${unit}`} · isi 1:2:…:${pl.slices.length}</div>
      <table class="ladder"><tr><th>#</th><th>range (di bawah harga)</th><th class="r">${isBnb ? "$ USD" : unit}</th><th></th></tr>
      ${pl.slices.map((s, i) => `<tr><td>${i + 1}</td><td>−${s.nearPct.toFixed(1)}% → −${s.farPct.toFixed(1)}%</td>
        <td class="r">${isBnb && s.usd != null ? fmtUsd(s.usd) : s.amount.toPrecision(5)}</td><td><span class="lbar" style="width:${Math.round(s.amount / mx * 120)}px"></span></td></tr>`).join("")}</table>
      <div class="muted">${isSolZap ? `Rentang mengikuti bin step ${Number(pl.binStep)} bp.` : `Range nempel ke grid tick pool (spacing ${pl.tickSpacing || r.tickSpacing || "?"}), jadi angkanya sedikit beda dari yang diminta.`}</div>`;
    planDone(true);
  }
  wireLine("#zWire");
  RangeBench.mount(r, bottom => { $("#zBottom").value = bottom; draw(); });
  draw();
  ["#zSize", "#zBottom", "#zTop", "#zSlices"].forEach(s => { $(s).oninput = draw; });
  $("#zBottom").addEventListener("input", () => RangeBench.typed(parseFloat($("#zBottom").value)));
  $("#zClose").onclick = closeModal;
  $("#zSkip").onclick = async () => {
    await post("/api/decide", { pool: r.pool, symbol: r.symbol, decision: "skip", sizeUsd: cur.sz,
      level: r.verdict.level, gatesFailed: r.verdict.gatesFailed, flags: r.verdict.flags });
    $("#zMsg").textContent = "Logged: skip → data/decisions.jsonl";
  };
  function paintFunds() {
    const el = $("#zFunds");
    if (!el) return;
    el.innerHTML = fundsLine(funds, cur ? cur.sz : size);
    const short = funds && funds.px && cur && funds.have + 1e-9 < cur.sz / funds.px;
    if ($("#zOpen")) $("#zOpen").disabled = !trade.ready() || !!short || !!$("#zMsg")?.dataset.operation || desk.submitting;
  }
  if (trade.ready()) quoteFunds(r).then(f => { funds = f; paintFunds(); });
  $("#zOpen").onclick = async () => {
    if (!trade.ready()) return;
    if (!cur.plan) { early = true; say("Menghitung range, habis ini langsung ke konfirmasi…"); clearTimeout(planTimer); loadPlan(); return; }
    said = false;
    const over = [...cur.gateFails, ...(cur.over ? [`${fmtUsd(cur.sz)} di atas cap loss budget ${fmtUsd(maxUsd)}`] : [])];
    const szLabel = isSolZap ? `${cur.rawSz} SOL (${fmtUsd(cur.sz)})` : fmtUsd(cur.sz);
    const btn = $("#zOpen"), message = $("#zMsg");
    if (message.dataset.operation || desk.submitting) return;
    let timer;
    btn.disabled = true;
    try {
      message.textContent = practice() ? "Simulasi di chain…" : "Approve (kalau perlu) + simulasi + kirim… (±10–60 detik)";
      const openBody = { pool: r.pool, symbol: r.symbol, usd: cur.sz, slices: cur.slices, top: cur.top, bottom: cur.bottom, override: over.length > 0 };
      if ($("#zAuto").value) openBody.autoPreset = $("#zAuto").value;
      if (isSolZap) openBody.sol = cur.rawSz;
      if (isSolZap && !practice()) {
        timer=setInterval(async()=>{
          if (!message.isConnected || !desk.submitting || !$("#liveReview") || $("#liveReview").open) return;
          const info=await syncDesk();
          const active=info?.items.find(i=>i.chain==="solana" && i.action==="open" && i.locked);
          if (active && timer && desk.submitting)
            message.textContent=ladderStatus(active);
        },3000);
      }
      const s = await trade.call("/api/trade/open", openBody, over.length ? `⚠ Entry check bilang jangan: ${over.join(" · ")}. Kalau dikirim, dicatat sebagai override.` : "");
      if (isSolZap && ["confirmation_unknown","partial"].includes(s.status) && s.operationId) {
        message.dataset.operation=s.operationId;
        message.textContent=ladderStatus(s);
        if (state.wallet) loadPortfolio(true);
        return;
      }
      message.innerHTML = s.ok ? `${stepsHtml(s)}<br>${s.dryRun ? "✓ Simulasi lolos." : `✓ Ladder kebuka${(s.positions || []).length ? ": posisi #" + s.positions.join(", #") : ""}.${openedRange(s, openBody.bottom)}${ruleSaid(s)}`}${practiceNote(s)}`
        : `<span class="neg">✗ ${esc(s.error || "gagal")}</span>`;
      if (s.ok && !s.dryRun) setTimeout(() => loadPortfolio(true), 4000);
    } catch (e) { message.innerHTML = `<span class="neg">✗ ${esc(e.message || e)}</span>`; }
    finally {
      clearInterval(timer);
      timer=null;
      btn.disabled = !!message.dataset.operation || !trade.ready();
    }
  };
}

// ---------- portfolio actions ----------
// One row = one thing you opened (a ladder or a single range). Buttons, results and auto
// rules are keyed by that row's id, so two positions in the same pool never share state.
state.busy = {};      // id -> text while an action runs
state.note = {};      // id -> { ok, html } result of the last action, kept across re-renders
function guard() {
  if (!trade.ready()) { alert(trade.why()); return false; }
  if (state.wallet.toLowerCase() !== (trade.info.wallet || "").toLowerCase()) { alert(`Portfolio lagi nampilin wallet lain. Trading wallet: ${trade.info.wallet}`); return false; }
  return true;
}
const rowOf = id => state.pf && state.pf.rows && state.pf.rows.find(x => x.id === id);
const posName = p => `${p.symbol}${p.ofPool > 1 ? " #" + p.nth : ""}`;
const idsOf = p => p.positions.map(x => x.tokenId);
const autoOf = id => (state.pf && state.pf.auto && state.pf.auto.rules && state.pf.auto.rules[id]) || null;
const autoGlobal = () => (state.pf && state.pf.auto && state.pf.auto.global) || (state.autoView && state.autoView.global) || (state.tight && state.tight.auto && state.tight.auto.global) || {};

async function act(p, url, body, confirmMsg, okText) {
  if (!guard() || state.busy[p.id]) return;
  state.busy[p.id] = practice() ? "simulasi…" : "jalan… (bisa 1–3 menit, jangan ditutup)";
  activity.kick();
  delete state.note[p.id];
  renderPortfolio();
  let target = p.id;
  try {
    const s = await trade.call(url, Object.assign({ id: p.id, pool: p.pool, symbol: p.symbol }, body), confirmMsg);
    if (s.ok) {
      target = s.newId || s.id || p.id;
      const steps = (s.steps || []).filter(x => x.hash).map(x => `${esc(x.step || "tx")} ${txLink(x.hash)}`).join(" · ");
      state.note[target] = { ok: true, html: s.noop ? esc(okText(s)) : s.dryRun
        ? `<span class="warn">🧪 simulasi lolos, tidak ada yang dikirim.</span> ${esc(okText(s))}`
        : `✓ ${esc(okText(s))}${steps ? "<br>" + steps : s.hash ? " " + txLink(s.hash) : ""}` };
      toast(`✓ ${posName(p)}: ${s.noop ? (s.note || "tidak ada yang diubah") : s.dryRun ? "simulasi lolos" : okText(s)}`);
    } else {
      state.note[p.id] = { ok: false, operationId:s.operationId, html: `✗ ${esc(s.stage || s.step || "")} ${esc(s.error || "gagal")}${s.status==="partial" ? "<br>Cek saldo dan posisi di Attention sebelum melanjutkan." : ""}` };
      toast(`✗ ${posName(p)}: ${s.error || "gagal"}`);
    }
  } catch (e) {
    state.note[p.id] = { ok: false, html: `✗ ${esc(e.message || e)}` };
  } finally {
    delete state.busy[p.id];
    await loadPortfolio(true);
    setTimeout(() => loadPortfolio(true), 6000);     // a slow RPC node may still show the old state
  }
}
const closePos = p => act(p, "/api/trade/close", { ids: idsOf(p) },
  `Close ${posName(p)} (${p.posCount} NFT)?\nTarik 100% likuiditas + klaim fee, satu transaksi.\nToken yang keluar TIDAK dijual (pakai Close+swap kalau mau).`, s => s.dryRun ? "Close." : "closed");
// Staked in an Aerodrome or Velodrome gauge: it earns a reward token, already counted in the fee.
const stakeSaid = p => p.staked ? ` · di-stake${p.rewards?.length ? `, reward ${p.rewards.map(r => `${r.amount.toFixed(2)} ${esc(r.symbol)}`).join(" + ")} (${mU(p.rewardUsd)})` : ""}` : "";
const claimPos = p => act(p, "/api/trade/claim", { ids: idsOf(p), feesUsd: p.feesUsd || 0 },
  `Claim fee ${posName(p)} (${mU(p.feesUsd)})?\nLikuiditas tetap di tempat, cuma fee yang diambil.`, s => s.note || "fee diklaim");
const shapeWord = p => p.posCount > 1 ? `${p.posCount} slice, lebar tiap slice sama seperti sekarang` : `1 range, lebar ${p.widthPct != null ? p.widthPct.toFixed(2) + "%" : "sama"}`;
// What a sale ends in. A claim + swap on BNB always buys USDT; the rest follows the chain, or the pool's quote.
const swapTo = p => ({ solana: "SOL", xlayer: "USDT0", bnb: p.quoteSymbol, rh: p.quoteSymbol })[chainId()] || "USDC";
const claimTo = p => chainId() === "bnb" ? "USDT" : swapTo(p);
function swapCostNote(p) {
  const fees = Number(p.feesUsd || 0), val = Number(p.valueUsd || 0), lpFee = Number(p.lpFeePct || 0.3);
  if (p.state === "above") return `\n✓ Posisi 100% ${p.quoteSymbol} — tidak ada token yang perlu di-swap (biaya swap ≈ $0).`;
  const tokenFrac = p.state === "below" ? 1.0 : 0.5;
  const estPct = lpFee + 0.4; // pool fee + ~0.4% price impact/slippage
  const estUsd = val * tokenFrac * (estPct / 100);
  const warn = fees < estUsd ? `\n⚠ PERINGATAN: fee terkumpul (${fmtUsd(fees)}) masih LEBIH KECIL dari estimasi biaya swap (~${fmtUsd(estUsd)})!` : "";
  return `\n📊 Fee terkumpul: ${fmtUsd(fees)} · Umur: ${age(p.heldHours)} · Est. biaya swap: ~${fmtUsd(estUsd)} (~${estPct.toFixed(1)}%)${warn}`;
}
const positionRefs = p => ["solana","rh"].includes(chainId()) ? {ids:idsOf(p)} : {};
const swapPos = p => act(p, "/api/trade/closeswap", positionRefs(p),
  `CLOSE + SWAP ${posName(p)}\nClose, lalu jual token yang keluar ke ${inkLike() ? swapTo(p) : p.quoteSymbol} (batal kalau > max loss di bawah harga pool).${swapCostNote(p)}\n\nLanjut?`,
  s => s.dryRun ? "Close lolos; jual token baru jalan kalau live." : "closed + swapped");
const reenterPos = p => act(p, "/api/trade/reenter", positionRefs(p),
  `RE-ENTRY ${posName(p)}\n1) Close (fee ikut)\n2) Jual token yang keluar ke ${p.quoteSymbol} (batal kalau > max loss di bawah harga pool)\n3) Buka lagi dengan bentuk yang sama: ${shapeWord(p)}, ${p.quoteSymbol} saja, tepat di bawah harga sekarang${swapCostNote(p)}\n\nTidak ada token yang dibeli. Lanjut?`,
  s => s.noop ? "Range sudah tepat di bawah harga dengan bentuk yang sama: tidak ada yang diubah." : s.dryRun ? `Close lolos; range baru ${shapeWord(p)}, ${p.quoteSymbol} saja, baru jalan kalau live.` : "re-entry selesai, range sama di harga sekarang. Auto buat posisi baru ini mati semua");
const tokLbl = t => (t && (t.symbol || String(t.token || t.mint || "?").slice(0, 8))) || "?";
async function cleanupWallet(btn) {
  if (!guard()) return;
  const confirmMsg = chainId() === "solana"
    ? "CLEANUP wallet Solana\nJual sisa token dari posisi lu (≥ 0.005 SOL) ke SOL lewat Jupiter/DLMM + tutup empty token account (balikin rent SOL).\nSOL/wSOL/USDC/USDT nggak dijual. Lanjut?"
    : chainId() === "ink"
    ? "CLEANUP wallet Ink\nJual sisa token dari posisi lu (yang nilainya ≥ $1) ke USDC lewat KyberSwap, batal per token kalau > max loss di bawah harga pasar.\nUSDT0/USDC/USDG/ETH/WETH nggak dijual. Lanjut?"
    : chainId() === "xlayer"
    ? "CLEANUP wallet X Layer\nJual sisa token dari posisi lu (yang nilainya ≥ $1) ke USDT0 lewat Uniswap, batal per token kalau > max loss di bawah harga pool.\nUSDT0/USDC/USDG/OKB/WOKB nggak dijual. Lanjut?"
    : chainId() === "bnb"
    ? "CLEANUP wallet BNB\nJual sisa token dari posisi lu (yang nilainya ≥ $1) ke USDT lewat KyberSwap, batal per token kalau hasilnya di bawah quote − slippage. Lanjut?"
    : chainId() === "rh"
    ? "CLEANUP wallet RH\nJual sisa token dari posisi lu (yang nilainya ≥ $1) ke USDG/ETH lewat pool terdalamnya, batal per token kalau > max loss di bawah harga pool.\nUSDG/ETH/WETH nggak dijual. Lanjut?"
    : "CLEANUP wallet\nJual sisa token dari posisi lu (yang nilainya ≥ $1) ke USDC/HYPE lewat pool terdalamnya, batal per token kalau > max loss di bawah harga pool.\nUSDC/HYPE/WHYPE nggak dijual. Lanjut?";
  btn.disabled = true;
  const old = btn.textContent;
  btn.textContent = "cleanup…";
  activity.kick();
  try {
    const s = await trade.call("/api/trade/cleanup", {}, confirmMsg.replace(/ Lanjut\?$/, ""));
    const lines = (s.tokens || s.sold || []).map(t => `${tokLbl(t)}: ${t.status || t.cls || "ok"}`);
    if (s.left && s.note) lines.push(s.note);
    if (s.closed) lines.push(`Closed ${s.closed} empty account (+${Number(s.rentSol || 0).toFixed(4)} SOL rent)`);
    alert(s.ok ? (s.dryRun ? "PRACTICE: simulasi.\n\n" : "Cleanup selesai.\n\n") + (lines.join("\n") || "Nggak ada sisa token.") : "Gagal: " + (s.error || "?"));
    loadPortfolio(true);
  } catch (e) { if (e.message !== "Dibatalkan") alert("Gagal: " + (e.message || e)); }
  finally { btn.disabled = false; btn.textContent = old; }
}

// ---------- bid-ask flip (per position) ----------
// bid (what you open, quote-only) the price fell through = all token: flip re-opens that token above the price.
// ask (token-only, from a flip) the price ran up through = all quote: flip re-opens it below the price.
function flipTo(p) {
  if (p.hooked || p.dynamicFee) return null;
  if (window.__lpChain === "solana") {
    if (p.kind === "ask") return p.state === "below" ? "ask" : "bid";
    return p.state === "above" ? "bid" : "ask";
  }
  if (p.kind === "ask") return p.state === "above" ? "bid" : null;
  return p.state === "below" ? "ask" : null;
}
function flipBtn(p, dis) {
  const to = flipTo(p);
  if (!to) return "";
  const isSol = window.__lpChain === "solana";
  const ready = (autoOf(p.id) || {}).flipReady || (p.kind === "ask" ? p.state === "above" : p.state === "below");
  const label = isSol
    ? (to === "ask" ? "🔁 Flip BidAsk" : "🔁 Flip → Bid")
    : `🔁 Flip → ${to}`;
  const tip = isSol
    ? (to === "ask"
        ? `Close posisi lama, pakai ${esc(p.symbol)} yang sudah ke-convert (TIDAK dijual), lalu buka lagi posisi Meteora BidAsk di ATAS harga dengan range sama seperti sebelumnya`
        : `Close posisi lama, lalu buka lagi SOL sebagai posisi Meteora BidAsk di BAWAH harga dengan range sama seperti sebelumnya`)
    : (to === "ask"
        ? `Close, lalu buka lagi ${esc(p.symbol)}-nya (nggak dijual) sebagai range bentuk sama di ATAS harga`
        : `Close, lalu buka lagi ${esc(p.quoteSymbol)}-nya sebagai range bentuk sama di BAWAH harga`);
  return `<button class="btn ${ready ? "go" : ""}" data-act="flip" data-id="${p.id}" ${dis} title="${tip}">${label}</button>`;
}
const flipPos = p => {
  const to = flipTo(p);
  const isSol = window.__lpChain === "solana";
  const rngInfo = p.widthPct != null ? ` (lebar range ~${Number(p.widthPct).toFixed(1)}%, bin span sama persis)` : " (range bin sama seperti sebelumnya)";
  const descAsk = isSol
    ? `3) Dibuka lagi full ${p.symbol} yang sudah ke-convert di ATAS harga sekarang pakai Meteora BidAsk${rngInfo}`
    : `3) Dibuka lagi full ${p.symbol} di ATAS harga sekarang (${shapeWord(p)}, bobot terbalik Bid-Ask: makin naik makin gede 1:2:...:n)`;
  return act(p, "/api/trade/flip", { to, depositUsd: p.depositUsd, ...positionRefs(p) },
    to === "ask"
      ? `FLIP → BIDASK (ASK) ${posName(p)}\n1) Close posisi lama (fee ikut di-claim)\n2) ${p.symbol} yang sudah ke-convert TIDAK dijual\n${descAsk}\n\nTokennya kejual jadi ${p.quoteSymbol} bertahap saat harga balik naik. Lanjut?`
      : `FLIP → BIDASK (BID) ${posName(p)}\n1) Close posisi lama (fee ikut di-claim)\n2) ${p.quoteSymbol} yang keluar dibuka lagi di BAWAH harga sekarang (${isSol ? `Meteora BidAsk${rngInfo}` : "mirrored Bid-Ask 1:2:...:n, makin turun makin gede"})\n\nLanjut?`,
    s => s.notReady ? "belum ketembus on-chain, nggak dikirim" : s.dryRun ? `Close lolos; flip → ${to} baru jalan kalau live.` : `flip BidAsk → ${to} selesai`);
};

// ---------- auto rules (per position) ----------
const ACT_WORD = { hold: "diam", reentry: "re-entry", rebalance: "re-entry", close: "close + swap" };
// Auto per position, as in DLMM Flip Terminal: three dropdowns on the row. Each one changes only its own
// part of the rule (merge), so TP, re-entry and flip can be set independently.
// A trailing stop that starts below the TP can close first. Said where the TP is set and shown.
const trailFirst = (a, tp) => tp && a.trailDrop && (a.trailStart || 0) < tp ? `trailing +${a.trailStart || 0}% / −${a.trailDrop}% bisa nutup duluan, dari sekitar ${pctSigned((a.trailStart || 0) - a.trailDrop)}` : "";
const pctSigned = v => `${v < 0 ? "−" : "+"}${Math.abs(+v.toFixed(2))}%`;
// What a stop loss is doing right now, in one line: on guard, or not and why. It never says "nyala" when it cannot close.
const TROUBLE = {
  price: "PnL posisi nggak kebaca", position: "data posisi nggak lengkap", portfolio: "portfolio nggak bisa dibaca",
  unconfirmed: "nunggu bacaan kedua", refused: "pengecekan sebelum kirim nolak", busy: "wallet lagi dipakai transaksi lain",
  failed: "percobaan nutup gagal, belum ada yang kekirim", reverted: "transaksi revert di chain", wallet: "wallet atau key belum kebaca",
};
const narrow = () => matchMedia("(max-width: 760px)").matches;
const ago = s => s < 90 ? `${Math.max(0, Math.round(s))} detik` : s < 5400 ? `${Math.round(s / 60)} menit` : `${Math.round(s / 3600)} jam`;
function stopWatch(p, a, g, every = (state.pf && state.pf.autoCheckSec) || 60) {
  const parts = [a.sl && `stop loss ${a.sl}%`, a.trailDrop && `trailing ${a.trailDrop}%`, a.beAt && "breakeven", a.tp && `TP +${a.tp}%`].filter(Boolean);
  if (!parts.length || !["armed", "failed", "attention", "running"].includes(a.status)) return "";
  const now = Date.now() / 1000, t = a.trouble, what = parts.join(" · ");
  const line = (cls, text) => `<div class="stopline ${cls}" role="status">${text}</div>`;
  if (g.paused || desk.paused) return line("off", `<b>Nggak jaga.</b> Semua auto lagi lo jeda.`);
  if (a.status === "running") return line("ok", `<b>Lagi nutup posisi.</b>`);
  if (a.status !== "armed") return line("bad", `<b>Nggak jaga lagi.</b> Auto berhenti, tutup manual atau nyalain lagi.`);
  if (t) return line("bad", `<b>${t.hit ? "Udah kena, belum nutup." : "Lagi nggak jaga."}</b> ${esc(TROUBLE[t.code] || "belum jelas")}, sudah ${ago(now - t.since)}.${t.tries ? ` ${t.tries}× nyoba, dicoba terus.` : " Dicoba terus."}`);
  const old = a.checkedAt ? now - a.checkedAt : null;
  if (old === null) return line("ok", `<b>Jaga:</b> ${esc(what)}. Cek pertama sebentar lagi.`);
  if (old > every * 4 + 120) return line("bad", `<b>Belum dicek ${ago(old)}.</b> LP Terminal di Mac mungkin mati atau macet.`);
  return line("ok", `<b>Jaga:</b> ${esc(what)}. Dicek ${ago(old)} lalu.`);
}
// PnL alerts: what they wait for, and which one the phone was told already. They never close anything.
function alertWatch(a, g) {
  const on = [a.alertUp, a.alertDown].filter(Boolean);
  if (!on.length || a.status !== "armed") return "";
  const told = Object.values(a.alertTold || {}), old = a.checkedAt ? Date.now() / 1000 - a.checkedAt : 0;
  const what = on.map(v => `${pctSigned(v)}${told.includes(v) ? " (udah dikabarin)" : ""}`).join(" atau ");
  return `🔔 Kabar PnL di ${what}${g.paused || desk.paused ? ", lagi dijeda" : old > ((state.pf && state.pf.autoCheckSec) || 60) * 4 + 120 ? `, belum dicek ${ago(old)}` : ""}`;
}
function autoCell(p) {
  const a = autoOf(p.id) || {}, g = autoGlobal(), live = a.status && a.status !== "done";
  const ask = p.kind === "ask";
  const tp = live ? a.tp || 0 : 0, choices = (state.pf.tpChoices || [3, 5, 10, 20]).slice();
  if (tp && !choices.includes(tp)) choices.push(tp);
  const tpOpts = [0, ...choices.sort((x, y) => x - y)].map(v => `<option value="${v}" ${v === tp ? "selected" : ""}>${v ? "TP +" + v + "%" : "auto TP: off"}</option>`).join("");
  const trailPresets = [["", "trailing: off"], ["3:1.5", "trail +3% / −1.5%"], ["5:2", "trail +5% / −2%"], ["10:3", "trail +10% / −3%"], ["15:5", "trail +15% / −5%"]];
  const curTrail = live && a.trailDrop ? `${a.trailStart || 0}:${a.trailDrop}` : "";
  if (curTrail && !trailPresets.some(([v]) => v === curTrail)) trailPresets.push([curTrail, `trail ${a.trailStart ? "+" + a.trailStart + "% / " : ""}−${a.trailDrop}%`]);
  const trailOpts = trailPresets.map(([v, t]) => `<option value="${v}" ${v === curTrail ? "selected" : ""}>${t}</option>`).join("");
  const above = live ? (a.above === "rebalance" ? "reentry" : a.above || "hold") : "hold";
  const reOpts = [["hold", "re-entry: off"], ["reentry", `re-entry ≥ +${g.reentryAbovePct ?? 5}% di atas range`]]
    .concat(above === "close" ? [["close", "naik lewat range: close + swap"]] : [])
    .map(([v, t]) => `<option value="${v}" ${v === above ? "selected" : ""}>${t}</option>`).join("");
  const flip = live ? a.flip || "off" : "off";
  const flipOpts = [["off", "flip: off"], ["alert", "flip: alert (tanya dulu)"], ["auto", "flip: auto"]]
    .map(([v, t]) => `<option value="${v}" ${v === flip ? "selected" : ""}>${t}</option>`).join("");
  const dis = p.hooked || p.dynamicFee ? "disabled" : "";
  let st = "";
  const watch = narrow() ? "" : stopWatch(p, a, g);          // on a phone it stands on the card, outside the fold
  if (a.status) {
    const m = esc(a.msg || "");
    const tinfo = a.trailDrop && a.peakPnlPct != null ? (a.trailStopPct != null ? ` · peak ${a.peakPnlPct >= 0 ? "+" : ""}${a.peakPnlPct}% / stop ${a.trailStopPct >= 0 ? "+" : ""}${a.trailStopPct}%` : ` · peak ${a.peakPnlPct >= 0 ? "+" : ""}${a.peakPnlPct}% (aktif +${a.trailStart || 0}%)`) : "";
    if (a.status === "armed") st = g.paused ? `<span class="tp warn">⏸ auto dijeda (semua)</span>` : `<span class="tp ${a.trouble ? "warn" : "on"}">${a.trouble ? "⏳ nyala tapi belum jalan" : "🎯 nyala"}${a.tp && p.pnlPct != null ? ` · TP kurang ${(a.tp - p.pnlPct).toFixed(2)}%` : ""}${tinfo}${trailFirst(a, a.tp) ? ` · ⚠ ${trailFirst(a, a.tp)}` : ""}${m ? " · " + m : ""}</span>`;
    else if (a.status === "running") st = `<span class="tp warn">⏳ lagi jalan: ${m}</span>`;
    else if (a.status === "done") st = `<span class="tp pos">✓ ${m}</span>`;
    else if (a.status === "failed") st = `<span class="tp neg">✗ ${m}</span> <button class="btn mini" data-act="resume" data-id="${p.id}">coba lagi</button>`;
    else if (a.status === "attention") st = `<span class="tp neg">⚠ ${m}</span> <button class="btn mini" data-act="resume" data-id="${p.id}">sudah dicek, lanjutkan</button>`;
  }
  const extra = live && (a.sl || a.beAt || (a.below && a.below !== "hold")) ? `<span class="achip">${[a.sl && `SL ${a.sl}%`, a.beAt && `BE +${a.beAt}%`, a.below && a.below !== "hold" && `↓ ${ACT_WORD[a.below]}`].filter(Boolean).join(" · ")}</span>` : "";
  const bell = alertWatch(a, g);
  const claimPresets = [
    ["off", "claim: off"],
    ["claim_swap:10:8:6:1", "💰 claim+swap ≥$10 · tok≥$8 · 6j"],
    ["claim_swap:15:10:6:1", "💰 claim+swap ≥$15 · tok≥$10 · 6j"],
    ["claim_swap:25:15:8:1", "💰 claim+swap ≥$25 · tok≥$15 · 8j"],
    ["claim:10:0:6:1", "💰 claim only ≥$10 · 6j"],
  ];
  const curClaim = live && a.claimMode && a.claimMode !== "off"
    ? `${a.claimMode}:${a.claimMinUsd || 0}:${a.claimMaxTokenUsd || 0}:${a.claimEveryHours || 0}:${a.claimOnAbove ? 1 : 0}`
    : "off";
  if (curClaim !== "off" && !claimPresets.some(([v]) => v === curClaim)) {
    claimPresets.push([curClaim, `💰 ${a.claimMode === "claim_swap" ? "claim+swap" : "claim"} ${a.claimMinUsd ? "≥$" + a.claimMinUsd : ""}${a.claimMaxTokenUsd ? " · tok≥$" + a.claimMaxTokenUsd : ""}${a.claimEveryHours ? " · " + a.claimEveryHours + "j" : ""}`]);
  }
  const claimOpts = claimPresets.map(([v, t]) => `<option value="${v}" ${v === curClaim ? "selected" : ""}>${t}</option>`).join("");
  const presetOpts = `<option value="">⚡ preset…</option><option value="safe">🛡 Safe (TP+10 · Trail 5/−2 · BE+4 · Re · Claim $12)</option><option value="runner">📈 Runner (Trail 8/−3 · BE+5 · Re · Claim $12)</option><option value="flip_pro">🔁 Flip Pro (Flip Auto · Trail 10/−3 · Claim $15)</option><option value="scalp">⚡ Scalp (TP+5 · Trail 3/−1.5 · SL−10 · Claim $10)</option><option value="clear">✕ Matikan semua</option>`;
  return `${watch}<div class="tpbox autosels">
      <select class="tpsel" data-autopreset="${p.id}" title="1-klik pasang paket rule auto (TP + Trailing + Breakeven + Re-entry / Flip + Auto Claim)">${presetOpts}</select>
      <select class="tpsel" data-autosel="tp" data-id="${p.id}" title="Auto TP: close semua NFT posisi ini + jual token ke ${esc(swapTo(p))} saat PnL ≥ target. Dicek server tiap ${state.pf.autoCheckSec || 60} detik selama LP Terminal jalan.">${tpOpts}</select>
      <select class="tpsel" data-autosel="trail" data-id="${p.id}" title="Trailing stop: begitu PnL nyentuh target aktif, server lacak puncak PnL dan auto close+swap ke ${esc(swapTo(p))} kalau turun sekian % dari puncak.">${trailOpts}</select>
      <select class="tpsel" data-autosel="claim" data-id="${p.id}" title="Auto Claim Hybrid (OR): total fee ≥ $X ATAU porsi shitcoin ≥ $Y (anti-dump) ATAU tiap N jam ATAU saat harga tembus atas range → claim (+ auto swap shitcoin ke ${esc(claimTo(p))}).">${claimOpts}</select>
      <select class="tpsel" data-autosel="above" data-id="${p.id}" ${ask ? "disabled" : ""} title="${ask ? "Posisi ask: kalau harga naik nembus, flip yang balikin jadi bid" : `Auto re-entry: harga naik keluar range (semua jadi ${esc(p.quoteSymbol)}) dan bertahan ≥ +${g.reentryAbovePct ?? 5}% di atas batas atas, server close + buka bentuk yang sama lagi di harga sekarang${g.respectEntryCheck === false ? "" : ", nunggu entry check pool lolos (harga 1 jam ≤ +5%)"}.`}">${reOpts}</select>
      <select class="tpsel" data-autosel="flip" data-id="${p.id}" ${dis} title="Bid-ask flip: posisi yang ketembus ke bawah (jadi token) nggak dijual, dibuka lagi bentuk sama di ATAS harga; ask yang ketembus ke atas balik jadi ${esc(p.quoteSymbol)} di BAWAH harga.">${flipOpts}</select>
      <button class="linkbtn" data-act="auto" data-id="${p.id}" title="Stop loss, custom trailing stop, breakeven stop, custom auto claim, aksi turun, dan detail rule">⋯ lainnya</button>${extra}${bell && !narrow() ? `<span class="achip">${bell}</span>` : ""}
    </div>${st ? `<div class="tpbox">${st}</div>` : ""}`;
}
async function applyAutoPreset(sel) {
  const id = sel.dataset.autopreset, preset = sel.value;
  if (!preset) return;
  const p = rowOf(id);
  if (!p) return;
  if (!guard()) { renderPortfolio(); return; }
  if (preset !== "clear" && !practice() && !confirm(`Pasang preset "${sel.options[sel.selectedIndex].text}" untuk ${posName(p)}?`)) { sel.value = ""; return; }
  try {
    const r = await trade.call("/api/auto/preset", { id, preset, pool: p.pool, symbol: p.symbol });
    if (!r.ok) throw new Error(r.error);
    state.pf.auto = r.auto;
    toast(`${posName(p)}: ${preset === "clear" ? "semua rule mati" : "⚡ preset " + preset + " aktif"}`);
  } catch (e) { alert("Gagal: " + e.message); }
  renderPortfolio();
}
async function setAutoSel(sel) {
  const p = rowOf(sel.dataset.id);
  if (!p) return;
  if (!guard()) { renderPortfolio(); return; }
  const kind = sel.dataset.autosel, v = sel.value, g = autoGlobal();
  const body = { id: p.id, merge: true };
  let ask = "";
  if (kind === "tp") {
    body.tp = +v || "";
    const a = autoOf(p.id) || {}, early = a.status !== "done" && trailFirst(a, +v);
    ask = +v ? `Nyalain AUTO TP ${posName(p)} di PnL +${v}%?\n\nKalau PnL posisi ini sampai +${v}%, server close semua NFT-nya + jual token ke ${swapTo(p)} pakai key di .env, tanpa nanya lagi.${early ? `\n\n⚠ ${early[0].toUpperCase()}${early.slice(1)}. Mau murni TP? Set trailing ke off.` : ""}` : "";
  } else if (kind === "trail") {
    if (!v) {
      body.trailStart = ""; body.trailDrop = "";
    } else {
      const [ts, td] = v.split(":").map(Number);
      body.trailStart = ts || ""; body.trailDrop = td || "";
      ask = `Nyalain TRAILING STOP ${posName(p)} (aktif ≥ +${ts || 0}%, turun ${td}% dari puncak)?\n\nKalau PnL sempat naik ≥ +${ts || 0}% lalu turun ${td}% dari puncaknya, server close semua NFT + jual token langsung ke ${swapTo(p)} pakai key di .env.`;
    }
  } else if (kind === "claim") {
    if (v === "off") {
      body.claimMode = "off"; body.claimMinUsd = ""; body.claimMaxTokenUsd = ""; body.claimEveryHours = ""; body.claimOnAbove = false;
    } else {
      const [cm, minU, tokU, hrs, onAb] = v.split(":");
      body.claimMode = cm; body.claimMinUsd = +minU || ""; body.claimMaxTokenUsd = +tokU || ""; body.claimEveryHours = +hrs || ""; body.claimOnAbove = onAb === "1";
      ask = `Nyalain AUTO CLAIM (${cm === "claim_swap" ? "Claim + Swap shitcoin → " + claimTo(p) : "Claim only"}) buat ${posName(p)}?\n\nTrigger: fee ≥ $${minU}${+tokU ? ` ATAU shitcoin ≥ $${tokU}` : ""}${+hrs ? ` ATAU tiap ${hrs} jam` : ""}${onAb === "1" ? " ATAU saat tembus atas range" : ""}.`;
    }
  } else if (kind === "above") {
    body.above = v;
    ask = v === "reentry" ? `Nyalain AUTO RE-ENTRY ${posName(p)}?\n\nKalau harga naik keluar range (semua jadi ${p.quoteSymbol}) dan bertahan ≥ +${g.reentryAbovePct ?? 5}% di atas batas atas range selama ${g.holdSec}s, server close lalu buka bentuk yang sama lagi di harga sekarang (${p.quoteSymbol} saja), tanpa nanya.\n${g.respectEntryCheck === false ? "" : "Dia nunggu entry check pool lolos dulu (harga 1 jam ≤ +5%).\n"}Jalan sekali: posisi barunya mulai dengan semua auto mati (TP, SL, dan lainnya).` : "";
  } else {
    body.flip = v;
    ask = v !== "off" ? `Nyalain FLIP (${v}) buat ${posName(p)}?\n\nKalau harga turun nembus seluruh posisi (jadi token semua) selama ${g.holdSec}s, posisi ditutup dan tokennya dibuka lagi bentuk sama di ATAS harga (nggak dijual). Kalau harga naik nembus ask itu, balik jadi ${p.quoteSymbol} di BAWAH harga.\n${v === "auto" ? "AUTO: server langsung kirim tx pakai key di .env, tanpa nanya." : "ALERT: lu dikabarin, tombol 🔁 Flip muncul di baris ini."}\nSesudah flip, posisi barunya mulai dengan semua auto mati.` : "";
  }
  if (ask && !practice() && !confirm(ask)) { renderPortfolio(); return; }
  try {
    const r = await trade.call("/api/auto/rule", body);
    if (!r.ok) throw new Error(r.error);
    state.pf.auto = r.auto;
    const msg = kind === "tp" ? (+v ? "TP +" + v + "%" : "TP mati")
      : kind === "trail" ? (v ? `📈 trailing ${v.replace(":", "% / −")}%` : "trailing mati")
      : kind === "claim" ? (v === "off" ? "auto claim mati" : "💰 auto claim aktif")
      : kind === "above" ? (v === "reentry" ? "♻️ re-entry nyala" : v === "close" ? "close kalau naik" : "re-entry mati")
      : (v === "off" ? "flip mati" : "🔁 flip " + v);
    toast(`${posName(p)}: ${msg}`);
  } catch (e) { alert("Gagal: " + e.message); }
  renderPortfolio();
}
document.addEventListener("change", e => {
  const ps = e.target.closest("[data-autopreset]");
  if (ps) return applyAutoPreset(ps);
  const s = e.target.closest("[data-autosel]");
  if (s) setAutoSel(s);
});

// ⚙ Auto (Portfolio bar): the limits every rule shares, what is armed, and the last decisions.
async function openAutoSettings() {
  let d;
  try { d = state.autoView = await getJson("/api/auto", null, 15000); } catch (e) { return alert("Gagal: " + e.message); }
  const g = d.global || {}, rules = d.rules || {};
  const names = {};
  for (const r of (state.pf && state.pf.rows) || []) names[r.id] = posName(r);
  const list = Object.entries(rules).map(([id, r]) => {
    const what = [r.tp && `TP +${r.tp}%`, r.sl && `SL ${r.sl}%`, r.trailDrop && `📈 trail ${r.trailStart ? "+" + r.trailStart + "%/" : ""}−${r.trailDrop}%`,
      r.beAt && `🛡 BE +${r.beAt}%`, r.alertUp && `🔔 +${r.alertUp}%`, r.alertDown && `🔔 ${r.alertDown}%`, r.claimMode && r.claimMode !== "off" && `💰 ${r.claimMode === "claim_swap" ? "claim+swap" : "claim"} ${r.claimMinUsd ? "$" + r.claimMinUsd : ""}`,
      r.above && r.above !== "hold" && `↑ ${ACT_WORD[r.above]}`,
      r.below && r.below !== "hold" && `↓ ${ACT_WORD[r.below]}`, r.flip && r.flip !== "off" && `🔁 flip ${r.flip}`].filter(Boolean).join(" · ");
    return `<div class="arow"><b>${esc(names[id] || r.symbol || id)}</b> <span class="muted">${esc(id)}</span> · ${esc(what)} · <span class="${r.status === "armed" ? "pos" : r.status === "done" ? "muted" : "warn"}">${esc(r.status)}</span>${r.msg ? ` <span class="muted">${esc(r.msg)}</span>` : ""}</div>`;
  }).join("") || `<div class="muted">Belum ada rule. Pasang dari dropdown preset / TP / trailing / claim / re-entry / flip di baris posisi.</div>`;
  const when = t => t ? new Date(t * 1000).toLocaleTimeString() : "";
  const log = (d.log || []).slice().reverse().map(x => `<div class="muted">${when(x.ts)} · ${esc(x.symbol || x.id || "")} · ${esc(x.kind || "")} ${esc(x.action || "")} ${esc(x.reason || x.error || "")}</div>`).join("") || `<div class="muted">log kosong</div>`;
  $("#modalCard").classList.add("wide");
  $("#modalCard").innerHTML = `<h3>⚙ Auto ${g.paused ? "· ⏸ DIJEDA" : ""} <span class="muted">${d.practice ? "PRACTICE: cuma simulasi" : "LIVE"} · dicek tiap ${d.autoCheckSec || 60} dtk di server Mac</span></h3>
    <p class="muted">Batas ini dipakai semua posisi. TP, SL, trailing stop, breakeven, dan auto claim langsung jalan; re-entry dan flip nunggu harga bertahan di luar range dulu.</p>
    <div class="aform agrid">
      <label>re-entry kalau harga di atas range ≥ <span><input id="gRe" value="${g.reentryAbovePct ?? 5}" inputmode="decimal"> %</span></label>
      <label>re-entry nunggu entry check lolos <span><input type="checkbox" id="gEntry" ${g.respectEntryCheck === false ? "" : "checked"}></span></label>
      <label>tahan di luar range <span><input id="gHold" value="${g.holdSec}" inputmode="numeric"> dtk</span></label>
      <label>jeda antar aksi <span><input id="gCool" value="${g.cooldownSec}" inputmode="numeric"> dtk</span></label>
      <label>maks re-entry / flip per posisi / hari <span><input id="gMax" value="${g.maxPerDay}" inputmode="numeric"> ×</span></label>
      <label>maks nilai posisi <span>$ <input id="gNot" value="${g.maxNotionalUsd}" inputmode="decimal"></span></label>
      <label>kabarin ask yang nunggu lebih dari <span><input id="gStale" value="${g.staleAskHours ?? 12}" inputmode="decimal"> jam</span></label>
      <label>💰 cooldown auto claim <span><input id="gClaimCd" value="${g.claimCooldownSec ?? 1800}" inputmode="numeric"> dtk</span></label>
      <label>💰 min shitcoin fee untuk auto swap <span>$ <input id="gClaimSwap" value="${g.claimMinSwapUsd ?? 3}" inputmode="decimal"></span></label>
    </div>
    <div class="acts"><button class="btn go" id="gSave">Simpan batas</button><button class="btn ${g.paused ? "" : "kill"}" id="gPause">${g.paused ? "▶ Lanjutkan semua auto" : "⏸ Jeda semua auto"}</button>
      <span class="spacer"></span><button class="btn" id="gClose">Tutup</button></div>
    <p class="${(state.pf.phone || []).length ? "muted" : "warn"}">${(state.pf.phone || []).length ? `Notif darurat ke HP lewat ${esc(state.pf.phone.join(" + "))}.` : "Notif HP belum diisi, jadi stop loss yang macet cuma kelihatan di layar ini. Isi NTFY_TOPIC atau Telegram di .env."}
      <button class="btn mini" id="gNotify">Tes notif</button> <span id="gNotifyMsg" role="status"></span></p>
    <h4>Rule yang terpasang</h4>${list}
    <h4>Log</h4><div class="alog">${log}</div>`;
  $("#modal").classList.remove("hidden");
  $("#gClose").onclick = closeModal;
  $("#gNotify").onclick = async () => {
    try { const r = await trade.call("/api/auto/notify-test", {}); $("#gNotifyMsg").textContent = r.ok ? "Terkirim, cek HP." : "Nggak terkirim. Cek isian .env."; }
    catch (e) { $("#gNotifyMsg").textContent = e.message; }
  };
  $("#gSave").onclick = () => setAutoGlobal({
    reentryAbovePct: $("#gRe").value, respectEntryCheck: $("#gEntry").checked, holdSec: $("#gHold").value,
    cooldownSec: $("#gCool").value, maxPerDay: $("#gMax").value, maxNotionalUsd: $("#gNot").value, staleAskHours: $("#gStale").value,
    claimCooldownSec: $("#gClaimCd").value, claimMinSwapUsd: $("#gClaimSwap").value,
  });
  $("#gPause").onclick = () => setAutoGlobal({ paused: !g.paused });
}
function openAuto(p) {
  if (!guard()) return;
  const kept = autoOf(p.id) || {}, a = kept.status === "done" ? { status: "done", msg: kept.msg } : kept, g = autoGlobal();   // finished: every part is off
  const norm = v => v === "rebalance" ? "reentry" : (v || "hold");
  const sel = (id, cur) => `<select id="${id}">${["hold", "reentry", "close"].map(v =>
    `<option value="${v}" ${v === norm(cur) ? "selected" : ""}>${v === "hold" ? "diam (nggak ngapa-ngapain)" : v === "reentry" ? "re-entry: tutup + buka lagi range yang sama di harga itu" : "close + swap ke " + esc(swapTo(p))}</option>`).join("")}</select>`;
  const num = (id, v, tone, sign, empty = "off") => `<span class="f ${tone}">${sign}<input id="${id}" value="${v || ""}" placeholder="${empty}" inputmode="decimal">%</span>`;
  const row = (text, field) => `<label><em>${text}</em>${field}</label>`;
  const claims = (a.claimMode || "off") !== "off", ranges = norm(a.above) !== "hold" || norm(a.below) !== "hold" || (a.flip || "off") !== "off";
  $("#modalCard").classList.remove("wide");
  $("#modalCard").innerHTML = `<div class="autosheet">
    <h3>${esc(posName(p))} ${qchip(p)}</h3>
    <p class="muted">Aturan buat posisi ini aja (#${p.positions[0].tokenId}${p.posCount > 1 ? " +" + (p.posCount - 1) : ""}). Dicek tiap ${state.pf.autoCheckSec || 60} detik selama LP Terminal jalan di Mac.</p>
    <section class="ag"><h4>Kabarin aja<small>Cuma notif, posisinya nggak ditutup</small></h4>
      ${row("PnL naik sampai", num("aUp", a.alertUp, "up", "+"))}
      ${row("PnL turun sampai", num("aDown", a.alertDown && Math.abs(a.alertDown), "down", "−"))}
      ${(state.pf.phone || []).length ? "" : `<p class="warn">Notif HP belum diisi, jadi kabarnya cuma kelihatan di layar ini. Isi NTFY_TOPIC atau Telegram di .env.</p>`}
    </section>
    <section class="ag"><h4>Tutup otomatis<small>Close + swap ke ${esc(swapTo(p))}</small></h4>
      ${row("Take profit", num("aTp", a.tp, "up", "+"))}
      ${row("Stop loss", num("aSl", a.sl && Math.abs(a.sl), "down", "−"))}
      ${row("Trailing stop<small>keluar kalau turun segini dari puncak</small>", num("aTrDrop", a.trailDrop, "down", "−"))}
      ${row("Trailing mulai aktif<small>kosong = langsung dari 0%</small>", num("aTrStart", a.trailStart, "up", "+", "0"))}
      ${row("Breakeven<small>kunci di 0% setelah untung segini</small>", num("aBe", a.beAt, "up", "+"))}
      ${a.peakPnlPct != null ? `<p class="muted">Puncak PnL <b>${a.peakPnlPct >= 0 ? "+" : ""}${a.peakPnlPct}%</b>${a.trailStopPct != null ? `, stop trailing sekarang di <b>${a.trailStopPct >= 0 ? "+" : ""}${a.trailStopPct}%</b>` : ""}</p>` : ""}
    </section>
    <details class="ag" ${claims ? "open" : ""}><summary><span>Ambil fee otomatis<small>${claims ? "nyala" : "mati"}</small></span></summary>
      <label class="col"><em>Mode</em>
        <select id="aClaimMode">${[["off", "off"], ["claim_swap", "Claim + auto swap shitcoin → " + esc(claimTo(p))], ["claim", "Claim saja (simpan di wallet)"]].map(([v, l]) => `<option value="${v}" ${v === (a.claimMode || "off") ? "selected" : ""}>${l}</option>`).join("")}</select></label>
      ${row("Total fee minimal", `<span class="f">$<input id="aClaimMin" value="${a.claimMinUsd || ""}" placeholder="12" inputmode="decimal"></span>`)}
      ${row("Porsi shitcoin minimal<small>anti-dump</small>", `<span class="f">$<input id="aClaimTok" value="${a.claimMaxTokenUsd || ""}" placeholder="8" inputmode="decimal"></span>`)}
      ${row("Paling lama tiap", `<span class="f"><input id="aClaimHrs" value="${a.claimEveryHours || ""}" placeholder="6" inputmode="decimal"> jam</span>`)}
      ${row("Ambil saat harga tembus atas range", `<input type="checkbox" id="aClaimAbove" ${a.claimOnAbove ? "checked" : ""}>`)}
    </details>
    <details class="ag" ${ranges ? "open" : ""}><summary><span>Kalau harga keluar range<small>${ranges ? "nyala" : "diam aja"}</small></span></summary>
      <label class="col"><em>Naik lewat atas<small>posisi jadi 100% ${esc(p.quoteSymbol)}, fee berhenti</small></em>${sel("aAbove", a.above)}</label>
      <label class="col"><em>Turun lewat bawah<small>posisi jadi 100% ${esc(p.symbol)}</small></em>${sel("aBelow", a.below)}</label>
      <label class="col"><em>Flip bid-ask<small>nyala = yang ketembus ke bawah nggak dijual, tapi dibuka lagi di ATAS harga (menggantikan aksi "turun" di atas); ask yang ketembus ke atas dibuka lagi di BAWAH harga</small></em>
        <select id="aFlip">${["off", "alert", "auto"].map(v => `<option value="${v}" ${v === (a.flip || "off") ? "selected" : ""}>${v === "off" ? "off" : v === "alert" ? "alert: kabarin + tombol Flip" : "auto: langsung flip"}</option>`).join("")}</select></label>
      <p class="muted">Re-entry = close, jual token ke ${esc(p.quoteSymbol)}, lalu buka lagi bentuk yang sama (${esc(shapeWord(p))}) pakai ${esc(p.quoteSymbol)} saja, tepat di bawah harga saat itu. Nunggu harga di luar <b>${g.holdSec}s</b>, jeda antar aksi <b>${g.cooldownSec}s</b>, maks <b>${g.maxPerDay}×</b>/hari, cuma kalau nilai posisi ≤ <b>${fmtUsd(g.maxNotionalUsd)}</b>. Kalau berhenti di tengah, rule dijeda dan nunggu lu.</p>
    </details>
    <p class="warn">${practice() ? "PRACTICE MODE: auto cuma mensimulasikan, tidak ada yang dikirim." : "LIVE: kalau syaratnya kena, server mengirim transaksi pakai key di .env tanpa nanya lagi."} Posisi baru (re-entry, flip, atau buka sendiri) selalu mulai dengan semua auto mati.</p>
    <div class="acts"><button class="btn go" id="aSave">Simpan</button><button class="btn" id="aOff">Matikan semua</button><span class="spacer"></span><button class="btn" id="aClose">Tutup</button></div>
    <div class="res" id="aMsg"></div></div>`;
  $("#modal").classList.remove("hidden");
  $("#aClose").onclick = closeModal;
  const send = async body => {
    try {
      const r = await trade.call("/api/auto/rule", Object.assign({ id: p.id }, body));
      if (!r.ok) throw new Error(r.error);
      state.pf.auto = r.auto;
      renderPortfolio();
      closeModal();
      toast(r.auto.rules[p.id] ? `🎯 Auto ${posName(p)} tersimpan` : `Auto ${posName(p)} mati`);
    } catch (e) { $("#aMsg").innerHTML = `<span class="neg">✗ ${esc(e.message)}</span>`; }
  };
  $("#aOff").onclick = () => send({});
  $("#aSave").onclick = () => {
    const body = {
      tp: $("#aTp").value.trim(), sl: $("#aSl").value.trim(),
      trailStart: $("#aTrStart").value.trim(), trailDrop: $("#aTrDrop").value.trim(),
      beAt: $("#aBe").value.trim(), alertUp: $("#aUp").value.trim(), alertDown: $("#aDown").value.trim(),
      claimMode: $("#aClaimMode").value, claimMinUsd: $("#aClaimMin").value.trim(),
      claimMaxTokenUsd: $("#aClaimTok").value.trim(), claimEveryHours: $("#aClaimHrs").value.trim(),
      claimOnAbove: $("#aClaimAbove").checked,
      above: $("#aAbove").value, below: $("#aBelow").value, flip: $("#aFlip").value,
    };
    const does = [body.tp && `TP +${body.tp}%`, body.sl && `SL −${Math.abs(body.sl)}%`,
      body.trailDrop && `Trailing stop (aktif +${body.trailStart || 0}%, turun ${body.trailDrop}%)`,
      body.beAt && `Breakeven stop (aktif +${body.beAt}%)`,
      body.claimMode !== "off" && `Auto Claim (${body.claimMode})`,
      body.above !== "hold" && `naik lewat atas → ${ACT_WORD[body.above]}`,
      body.below !== "hold" && body.flip === "off" && `turun lewat bawah → ${ACT_WORD[body.below]}`,
      body.flip !== "off" && `flip bid-ask: ${body.flip}`].filter(Boolean);
    if (does.length && !practice() && !confirm(`Nyalain AUTO buat ${posName(p)}?\n\n${does.join("\n")}\n\nServer bakal mengirim transaksi sendiri saat syaratnya kena.`)) return;
    send(body);
  };
}
async function resumeAuto(id) {
  if (!guard()) return;
  const a = autoOf(id);
  if (!a || !confirm(`Lanjutkan auto buat posisi ini?\n\nTerakhir: ${a.msg || a.status}\n\nPastikan wallet dan posisinya sudah lu cek.`)) return;
  try { state.pf.auto = (await trade.call("/api/auto/resume", { id })).auto; renderPortfolio(); } catch (e) { alert(e.message); }
}
async function setAutoGlobal(patch) {
  if (!guard()) return;
  try {
    const r = await trade.call("/api/auto/global", patch);
    if (state.pf) { state.pf.auto = r.auto; renderPortfolio(); }
    if (state.tight) { state.tight.auto = r.auto; if (state.view === "tight") renderTight(); }
    if ($("#gSave") && !$("#modal").classList.contains("hidden")) openAutoSettings();
    toast(r.auto.global.paused ? "⏸ Semua auto dijeda" : "Setting auto tersimpan");
  } catch (e) { alert(e.message); }
}

// ---------- liquidity depth (per position) ----------
state.depthOpen = store.get("depthOpen", {});   // id -> true while the chart is shown
state.depth = {};                               // id -> last read (or { error })
async function loadDepth(id) {
  try { state.depth[id] = await getJson(`/api/depth?wallet=${encodeURIComponent(state.wallet)}&id=${encodeURIComponent(id)}`, null, 30000); }
  catch (e) { state.depth[id] = Object.assign({}, state.depth[id], { error: e.message, t: Date.now() / 1000 }); }
  paintDepth(id);
}
function toggleDepth(id) {
  if (state.depthOpen[id]) delete state.depthOpen[id]; else state.depthOpen[id] = true;
  store.set("depthOpen", state.depthOpen);
  renderPortfolio();
}
function paintDepth(id) {
  const p = rowOf(id);
  document.querySelectorAll(`[data-depth="${id}"]`).forEach(el => { el.innerHTML = p ? depthChart(p, state.depth[id]) : ""; });
}
function depthChart(p, d) {
  if (!d) return `<div class="muted">Baca liquidity depth dari pool…</div>`;
  if (!d.segments) return `<div class="neg">Depth gagal: ${esc(d.error || "?")}</div>`;
  const N = isPhone() ? 40 : 72, W = 720, H = 150, top = 26, base = H - 4;
  const span = d.hi - d.lo, step = span / N;
  // tick-weighted average liquidity per bar
  const bars = [];
  for (let i = 0; i < N; i++) {
    const a = d.lo + i * step, b = a + step;
    let sum = 0;
    for (const s of d.segments) { const o = Math.min(b, s.b) - Math.max(a, s.a); if (o > 0) sum += s.L * o; }
    bars.push({ a, b, L: sum / step });
  }
  const max = Math.max(...bars.map(x => x.L)) || 1;
  // price rises left to right. When the quote is token0 a higher tick is a lower token price, so mirror.
  const X = t => (p.flip ? (d.hi - t) : (t - d.lo)) / span * W;
  const px = t => p.tokenUsd == null ? null : p.tokenUsd * Math.pow(1.0001, p.flip ? -(t - d.tick) : (t - d.tick));
  const inMine = (a, b) => d.ranges.some(r => Math.min(b, r[1]) - Math.max(a, r[0]) > 0);
  const bw = W / N;
  const rects = bars.map(x => {
    const h = Math.max(x.L > 0 ? 1.5 : 0.5, x.L / max * (base - top));
    const x0 = Math.min(X(x.a), X(x.b));
    return `<rect class="dbar ${inMine(x.a, x.b) ? "mine" : ""}" x="${(x0 + 0.5).toFixed(1)}" y="${(base - h).toFixed(1)}" width="${Math.max(1, bw - 1).toFixed(1)}" height="${h.toFixed(1)}"><title>${fmtUsd(px(p.flip ? x.b : x.a))} → ${fmtUsd(px(p.flip ? x.a : x.b))}</title></rect>`;
  }).join("");
  const band = d.ranges.map(r => { const x0 = Math.min(X(r[0]), X(r[1])), x1 = Math.max(X(r[0]), X(r[1])); return `<rect class="dmine" x="${x0.toFixed(1)}" y="${top}" width="${Math.max(1, x1 - x0).toFixed(1)}" height="${base - top}"></rect>`; }).join("");
  const xp = Math.max(1, Math.min(W - 1, X(d.tick + 0.5)));
  const label = `harga pool ${fmtUsd(p.tokenUsd)}`;
  const lw = label.length * 6.6 + 14, lx = Math.max(2, Math.min(W - lw - 2, xp - lw / 2));
  const share = d.sharePct == null ? "" : d.mine > 0
    ? ` · likuiditas lu di harga sekarang <b>${d.sharePct < 0.01 ? "<0.01" : d.sharePct.toFixed(2)}%</b> dari yang aktif`
    : ` · posisi lu lagi tidak aktif di harga sekarang`;
  const loPx = px(p.flip ? d.hi : d.lo), hiPx = px(p.flip ? d.lo : d.hi);
  return `<svg class="depth" viewBox="0 0 ${W} ${H}" preserveAspectRatio="none" role="img" aria-label="liquidity depth">
      ${band}${rects}
      <line class="dpx" x1="${xp.toFixed(1)}" x2="${xp.toFixed(1)}" y1="${top - 4}" y2="${base}"></line>
    </svg>
    <div class="dlabel" style="left:${(lx / W * 100).toFixed(2)}%">${label}</div>
    <div class="daxis"><span>${fmtUsd(loPx)}</span><span class="muted"><i class="dkey mine"></i> range lu <i class="dkey"></i> likuiditas pool${share}${d.clipped ? " · dipotong di sekitar harga" : ""}${d.error ? ` · <span class="warn">refresh gagal</span>` : ""}</span><span>${fmtUsd(hiPx)}</span></div>`;
}
function depthBox(p) {
  if (!state.depthOpen[p.id]) return "";
  const d = state.depth[p.id];
  if (!d || (Date.now() / 1000 - (d.t || 0) > 25 && !d.loading)) {
    state.depth[p.id] = Object.assign({}, d, { loading: true, t: d && d.t });
    setTimeout(() => loadDepth(p.id), 0);
  }
  return `<div class="depthbox"><div class="dtitle">LIQUIDITY DEPTH <span class="muted">${esc(p.symbol)} / ${esc(p.quoteSymbol)} · dibaca dari tick pool</span></div><div class="dwrap" data-depth="${p.id}">${depthChart(p, d && d.segments ? d : (d && d.error ? d : null))}</div></div>`;
}

// ---------- portfolio ----------
function safePfRow(p) {
  if (!p || typeof p !== "object") return p;
  const numOrNull = v => { const n = toNum(v); return isFinite(n) ? n : null; };
  const numOr0 = v => { const n = toNum(v); return isFinite(n) ? n : 0; };
  p._fees=p.feesUsd;
  p._net=p.pnlUsd;
  p.valueUsd = numOr0(p.valueUsd);
  p.feesUsd = numOr0(p.feesUsd);
  p.depositUsd = numOr0(p.depositUsd);
  p.pnlUsd = numOr0(p.pnlUsd);
  p.pnlPct = numOrNull(p.pnlPct);
  p.heldHours = numOrNull(p.heldHours);
  p.rangePct = numOrNull(p.rangePct);
  p.edgePct = numOrNull(p.edgePct);
  p.widthPct = numOrNull(p.widthPct);
  p.mcapUsd = numOrNull(p.mcapUsd);
  p.capLo = numOrNull(p.capLo);
  p.capHi = numOrNull(p.capHi);
  p.poolFeeDay1h = numOrNull(p.poolFeeDay1h);
  p.poolFeeDay24h = numOrNull(p.poolFeeDay24h);
  p.poolApy24h = numOrNull(p.poolApy24h);
  p.poolVol24h = numOrNull(p.poolVol24h);
  p.poolTvlUsd = numOrNull(p.poolTvlUsd);
  p.claimedUsd = numOr0(p.claimedUsd);
  p.realizedDayPct = numOrNull(p.realizedDayPct);
  p.feePerHourUsd = numOrNull(p.feePerHourUsd);
  p.breakevenHours = numOrNull(p.breakevenHours);
  p.lpFeePct = numOrNull(p.lpFeePct);
  p.positions = Array.isArray(p.positions) && p.positions.length ? p.positions : [{ tokenId: String(p.id || p.pool || "?").slice(0, 10) }];
  p.posCount = Number(p.posCount || p.positions.length || 1);
  p.inRangeCount = Number(p.inRangeCount || 0);
  p.events = Array.isArray(p.events) ? p.events : [];
  return p;
}
let pfSeq = 0;
async function loadPortfolio(force) {
  const w = $("#wallet").value.trim();
  if (!w) return;
  const seq = ++pfSeq;
  state.wallet = w;
  store.set("wallet", w);
  if (!state.pf) { $("#pfEmpty").classList.remove("hidden"); $("#pfEmpty").textContent = "Baca posisi dari chain… (pertama kali scan histori NFT, bisa ±10–30 detik)"; }
  let pf;
  try { pf = await getJson(`/api/portfolio?wallet=${encodeURIComponent(w)}${force ? "&force=1" : ""}`, null, 300000); }
  catch (e) {
    // keep showing the last good read; a failed refresh should not blank the table
    if (seq !== pfSeq) return;
    if (state.pf && !state.pf.error) { state.pf.stale = e.message; renderPortfolio(); return; }
    pf = { error: e.message };
  }
  if (seq !== pfSeq) return;
  if (pf && Array.isArray(pf.rows)) pf.rows = pf.rows.map(safePfRow);
  state.pf = pf;
  renderPortfolio();
  renderTop();
}
function stateWord(p) {
  const single = p.posCount === 1;
  if (p.kind === "ask") {
    if (p.state === "below") return `ask: pegang ${p.symbol}, nunggu harga naik masuk range`;
    if (p.state === "above") return `ask ketembus ke atas: 100% ${p.quoteSymbol} (flip → bid)`;
    if (p.state === "in") return "ask in range: token lagi kejual jadi quote, dapet fee";
  }
  if (p.state === "in") return single && p.edgePct != null ? `in range · ${p.edgePct.toFixed(2)}% ke tepi terdekat` : "in range, dapet fee";
  if (p.state === "above") return single ? `harga di ATAS range: 100% ${p.quoteSymbol}, fee berhenti` : `di atas ladder (masih ${p.quoteSymbol}), nunggu harga turun`;
  if (p.state === "below") return single ? `harga di BAWAH range: 100% ${p.symbol}` : "lewat bawah ladder (pegang token)";
  return "di celah antar slice";
}
// One signer per chain. The server owns the lock and the unresolved-operation record.
const desk={items:[],mode:null,paused:false,filter:"all",submitting:false,seq:0};
function localIcon(url) { return typeof url==="string" && /^\/(?![\\/])/.test(url); }
function solanaPreview(plan) {
  if (!plan || !Array.isArray(plan.slices)) return null;
  const slices=plan.slices.map(s=>({...s,amount:Number(s.amount??s.sol)}));
  const total=Number(plan.total??plan.sol);
  if (!(total>0 && Number.isFinite(total) && Number.isFinite(plan.realEnd)) ||
      slices.some(s=>!(s.amount>0) || ![s.amount,s.nearPct,s.farPct].every(Number.isFinite))) return null;
  return {...plan,slices,total,quoteSymbol:"SOL"};
}
function expiredOpen(item) {
  const delivery=item.delivery;
  const reason=({
    accepted:"RPC menerima signature, tetapi transaksi tidak ditemukan di chain",
    rate_limited:"RPC membatasi permintaan (429)",
    no_ack:"Tidak ada tanda terima dari RPC",
    mismatch:"Signature balasan RPC tidak cocok"
  })[delivery?.result] || "Transaksi tidak ditemukan di chain";
  return "Blockhash kedaluwarsa. "+reason+". Cek posisi sebelum buka lagi.";
}
function expiryHistory(item) {
  if (item?.action!=="open" || item.status!=="expired") return "";
  const sig=item.hashes?.[0];
  if (typeof sig!=="string" || !/^[1-9A-HJ-NP-Za-km-z]{80,90}$/.test(sig)) return "";
  const when=Number.isFinite(item.started) ? new Date(item.started*1000).toLocaleString("id-ID") : "";
  return `<article><small>SOLANA / open · ${esc(when)}</small>
    <h3>Riwayat · expired</h3><p>${esc(expiredOpen(item))}</p>
    <p>Signature lokal · ${Number.isInteger(item.delivery?.forwards) ? item.delivery.forwards+" penerusan tambahan dengan signature yang sama" : "cek di explorer"}</p>
    <code>${esc(sig)}</code></article>`;
}
function swapProgress(r) {
  if (r.chain!=="solana" || r.stage!=="swap" || !["reenter","closeswap"].includes(r.action)
      || !r.completedStages?.includes("close_position")) return "";
  const status=({expired:"Swap kedaluwarsa tanpa bukti berhasil.",reverted:"Swap gagal di chain.",
    confirmed:"Swap terkonfirmasi. Periksa hasilnya di wallet."})[r.swapOutcome] ||
    (r.checking?"Swap belum terverifikasi. Jangan kirim ulang.":"Periksa hasil swap di wallet.");
  const next=r.action==="reenter"?"Belum ada bukti buka ulang dari aksi ini.":"Close + Swap tidak membuka posisi baru.";
  return "Close terkonfirmasi. "+status+" "+next;
}
function ladderStatus(item) {
  const {completed,total}=item.ladder||{};
  const prefix=Number.isInteger(completed) && Number.isInteger(total) ?
    `${completed}/${total} slice terkonfirmasi. ` : "";
  if (item.locked) return prefix+"Eksekusi berjalan. Jangan kirim ulang.";
  if (item.status==="partial") return prefix+"Sebagian ladder sudah masuk. Eksekusi berhenti. Cek Attention.";
  return prefix+"Eksekusi berhenti. Status transaksi belum pasti. Cek Attention. Jangan kirim ulang.";
}
function locked() {
  const event=desk.items.find(r=>r.chain===chainId() && r.locked);
  return event ? "Locked · sedang diproses" : "";
}
function rangeData(p) {
  let lo=toNum(p.rangeMin), hi=toNum(p.rangeMax), px=toNum(p.price??p.priceUsd??p.tokenUsd);
  let unit=p.price!=null ? p.quoteSymbol||"" : "USD";
  if (!(lo>0 && hi>=lo && px>0) && px>0 && [p.tick,p.tickLower,p.tickUpper].every(Number.isFinite)) {
    [lo,hi]=[p.tickLower,p.tickUpper].map(t=>px*1.0001**((p.flip?-1:1)*(t-p.tick))).sort((a,b)=>a-b);
  }
  if (!(lo>0 && hi>=lo && px>0)) {
    lo=toNum(p.capLo); hi=toNum(p.capHi); px=toNum(p.mcapUsd); unit="MC USD";
  }
  if (![px,lo,hi].every(Number.isFinite) || !(lo>0 && hi>=lo && px>0)) return null;
  const inside=p.state==="in" && px>=lo && px<=hi;
  const distance=Math.min(Math.abs(px-lo),Math.abs(px-hi))/px*100;
  const ratio=hi===lo ? (px===lo?.5:px<lo?-1:2) : (px-lo)/(hi-lo);
  return {lo,hi,px,unit,distance,inside,ratio};
}
function matchesPosition(p,rules) {
  const d=rangeData(p);
  switch (desk.filter) {
    case "in":return p.state==="in";
    case "near":return d?.inside && d.distance<=5;
    case "out":return ["above","below"].includes(p.state);
    case "attention":return rules[p.id]?.status==="attention" ||
      desk.items.some(e=>e.chain===chainId() && e.requiresAttention && (!e.id || e.id===p.id));
    default:return true;
  }
}
// Bins: under the price the position holds the quote coin, above it the token.
function rangeStrip(p, big = false) {
  const d=rangeData(p);
  if (!d) return '<div class="rangeViz muted">Harga atau batas belum tersedia</div>';
  const x=Math.min(232,Math.max(8,24+d.ratio*192));
  const label=(d.distance<.01 && d.distance>0?"<0.01":d.distance.toFixed(2))+
    (d.inside?"% ke OOR":"% ke batas");
  const fmt=v=>Number(v.toPrecision(5)).toString();
  const color=d.inside?(d.distance<=5?"warn":"pos"):"neg";
  if (big) {
    const loPct=(d.lo-d.px)/d.px*100, hiPct=(d.hi-d.px)/d.px*100;
    const dp=v=>`${v>0?"+":v<0?"-":""}${Math.abs(v)<.05 && v!==0?"<0.1":Math.abs(v).toFixed(1)}%`;
    return `<div class="rangeViz pos-rviz ${color}"><div class="pos-rviz-top"><b>${fmt(d.px)} ${esc(d.unit)}</b><span>${esc(label)}</span></div>
      <svg role="img" aria-label="${esc(label)}" viewBox="0 0 240 40">
        ${Array.from({ length: 28 }, (_, k) => { const at = 8 + k * 8, held = at >= 24 && at < 216; return `<rect x="${at}" y="${held ? 5 : 28}" width="6.2" height="${held ? 28 : 5}" rx="1.2" class="${!held ? "rb-out" : at + 3 < x ? "rb-q" : "rb-t"}"/>`; }).join("")}
        <path d="M${x} 2V38" class="rb-at"/>
      </svg><div class="pos-lims"><span><small>Bawah</small><b>${fmt(d.lo)}</b> <em>${dp(loPct)}</em></span><span class="r"><small>Atas</small><b>${fmt(d.hi)}</b> <em>${dp(hiPct)}</em></span></div></div>`;
  }
  return `<div class="rangeViz ${color}"><div><b>${fmt(d.px)} ${esc(d.unit)}</b><span>${esc(label)}</span></div>
    <svg role="img" aria-label="${esc(label)}" viewBox="0 0 240 22">
      ${Array.from({ length: 28 }, (_, k) => { const at = 8 + k * 8, held = at >= 24 && at < 216; return `<rect x="${at}" y="${held ? 4 : 17}" width="6.4" height="${held ? 16 : 3}" rx="1" class="${!held ? "rb-out" : at + 3 < x ? "rb-q" : "rb-t"}"/>`; }).join("")}
      <path d="M${x} 1V21" class="rb-at"/>
    </svg><div class="muted"><span>${fmt(d.lo)}</span><span>${fmt(d.hi)}</span></div></div>`;
}
function breakdown(p, wide = false) {
  // Signed LP minus hold, excluding fees. Never infer IL from absolute PnL.
  const il=Number.isFinite(toNum(p.ilUsd))?Number(p.ilUsd):
    Number.isFinite(toNum(p.holdUsd)) && p.holdUsd>0 ? p.valueUsd-p.holdUsd : null;
  const known=il!==null && Number.isFinite(toNum(p._fees));
  const margin=known?Number(p._fees)+p.claimedUsd+il:null;
  const money=v=>Number.isFinite(toNum(v))?fmtUsd(Number(v)):"—";
  const signedMoney=v=>Number.isFinite(toNum(v))?(Number(v)>0?"+":"")+fmtUsd(Number(v)):"—";
  const cover=`<span class="cover ${known?(margin>=0?"pos":"warn"):"muted"}" title="Fee claimed + unclaimed dibanding IL">
    ${known?(margin>=0?"Fee menutup IL":"Kurang "+money(-margin)):"IL · basis hold belum tersedia"}</span>`;
  if (wide) {
    const feeTot=Number.isFinite(toNum(p._fees))?Number(p._fees)+(Number(p.claimedUsd)||0):null;
    return `<div class="breakdown pos-fee-body"><div class="pos-fee-head"><span>Fee vs IL</span>${cover}</div>
      <div class="sk-stats"><div><small>Fee${p.claimedUsd?" total":""}</small><b class="${feeTot>0?"pos":""}">${signedMoney(feeTot)}</b></div>
        <div><small>IL</small><b class="${il<0?"neg":il>0?"pos":""}">${signedMoney(il)}</b></div>
        <div><small>Selisih</small><b class="${known?(margin>=0?"pos":"neg"):"muted"}">${signedMoney(margin)}</b></div></div></div>`;
  }
  return `<div class="breakdown"><div>Unclaimed <b>${money(p._fees)}</b> · IL <b>${money(il)}</b></div>
    <div>Net PnL <b>${money(p._net)}</b></div>
    ${cover}</div>`;
}
function paintRPC() {
  const p=state.pf, el=$("#rpcHealth");
  const age=p?.t?Math.max(0,Math.round(Date.now()/1000-p.t)):null;
  const stale=p?.error || p?.stale || p?.partial || age>90;
  el.textContent="RPC · "+(stale?"Cek data":age==null?"—":age+"s");
  el.className=stale?"warn":age==null?"muted":"pos";
  el.title="Umur data portfolio, bukan ping RPC langsung";
}
async function control(path,data,chain=chainId()) {
  if (trade.info?.pin && !trade.info.local && !trade.pin) {
    trade.pin=prompt("PIN terminal");
    if (!trade.pin) throw Error("Dibatalkan");
  }
  try {
    return await getJson(path+"?chain="+encodeURIComponent(chain),{method:"POST",
      headers:{"Content-Type":"application/json","X-LP-Trade":"1"},
      body:JSON.stringify({...data,chain,pin:trade.pin})},10000);
  } catch(e) {trade.pin=null;throw e;}
}
async function syncDesk() {
  const seq=++desk.seq;
  try {
    const r=await getJson("/api/execution",null,8000);
    if (seq!==desk.seq) return null;
    if (!r.ok || typeof r.practice!=="boolean" || typeof r.paused!=="boolean" || !Array.isArray(r.items)) throw Error("Invalid status");
    const recovered=r.solanaRecovery;
    if(chainId()==="solana" && recovered && recovered.operationId!==desk.recovered){
      desk.recovered=recovered.operationId;
      for (const [id,note] of Object.entries(state.note || {})) {
        if (note?.operationId===recovered.operationId) delete state.note[id];
      }
      if ($("#attentionDrawer").open) {
        if (r.lastSolanaExpiry) renderAttention(r);
        else $("#attentionDrawer").close();
      }
      toast(recovered.status==="confirmed" ? "Solana · posisi sudah masuk. Jangan buka ulang." :
        recovered.status==="expired" && recovered.action==="open" ? "Solana · expired. Detail di Attention." :
        "Solana · "+recovered.status+" · kunci dibuka otomatis. Tidak ada pengiriman ulang.");
      if(state.wallet) loadPortfolio(true);
    }
    const msg=$("#zMsg"), button=$("#zOpen");
    if (chainId()==="solana" && msg?.dataset?.operation && button) {
      const id=msg.dataset.operation;
      const current=r.items.find(i=>i.operationId===id);
      if (recovered?.operationId===id) {
        msg.textContent=recovered.status==="confirmed" ? "✓ Ladder terkonfirmasi. Cek portfolio." :
          recovered.status==="expired" && recovered.action==="open" ? expiredOpen(recovered)+" Signature di Attention." :
          "Transaksi "+recovered.status+". Tidak dikirim ulang. Refresh harga sebelum mencoba lagi.";
        delete msg.dataset.operation;
      } else if (current) {
        msg.textContent=ladderStatus(current);
      } else {
        msg.textContent="Status berubah. Cek Activity dan portfolio sebelum membuka lagi.";
        delete msg.dataset.operation;
      }
      button.disabled=!trade.ready() ||
        r.items.some(i=>i.chain==="solana" && i.locked);
    }
    const changed=JSON.stringify(desk.items)!==JSON.stringify(r.items);
    Object.assign(desk,{items:r.items,paused:r.paused,mode:r.practice});
    if (changed && $("#attentionDrawer").open) renderAttention(r);
    const n=r.items.filter(i=>i.requiresAttention).length;
    const checking=r.items.filter(i=>i.checking).length;
    const manual=n-checking;
    const running=r.items.filter(i=>i.locked).length;
    $("#autoState").textContent=r.paused?"Auto · dijeda":"Auto · siap";
    $("#pauseAll").disabled=false;
    $("#pauseAll").textContent=r.paused?"Resume all":"Pause all";
    $("#pauseAll").classList.toggle("resume",r.paused);
    $("#attentionBtn").textContent="Attention · "+n;
    $("#notice").classList.toggle("hidden",!n && !running);
    $("#notice").textContent=[manual?manual+" catatan eksekusi":"",checking?checking+" dicek otomatis":"",running?running+" sedang berjalan":""].filter(Boolean).join("  /  ")+"   →   Detail eksekusi";
    $("#practiceBar").classList.toggle("live",!r.practice);
    $("#practiceBar").textContent=r.practice?"PRACTICE MODE":"LIVE REAL MONEY";
    if(changed && state.pf) renderPortfolio();
    paintRPC();
    return r;
  } catch {
    if (seq!==desk.seq) return null;
    $("#practiceBar").textContent="MODE UNKNOWN";
    $("#autoState").textContent="Status gagal";
    $("#pauseAll").disabled=true;
    $("#notice").classList.remove("hidden");
    $("#notice").textContent="Status eksekusi tidak tersedia · periksa lagi";
    return null;
  }
}
async function showAttention() {
  const dialog=$("#attentionDrawer"), panel=$("#reviewItems");
  if (!dialog.open) dialog.showModal();
  panel.textContent="Memuat eksekusi…";
  const data=await syncDesk();
  if (!data) {panel.textContent="Gagal membaca status. Tutup dan buka lagi.";return;}
  renderAttention(data);
}
function renderAttention(data) {
  const panel=$("#reviewItems");
  const history=expiryHistory(data.lastSolanaExpiry);
  if (!data.items.length && !history) {panel.textContent="Tidak ada eksekusi tertunda.";return;}
  panel.innerHTML=data.items.map((r,i)=>`<article>
    <small>${esc(r.chain.toUpperCase())} / ${esc(r.action||"Trade")} · ${esc(r.id||"wallet")}</small>
    ${r.chain==="solana" && r.operationId ? `<p>#${esc(r.operationId.slice(0,8))}${typeof r.auto==="boolean" ? r.auto?" · Auto":" · Manual":""}</p>` : ""}
    <h3 class="${r.locked?"muted":"warn"}">${esc(r.status)}</h3>
    ${swapProgress(r) ? `<p>${esc(swapProgress(r))}</p>` : ""}
    ${r.ladder ? `<p>${esc(ladderStatus(r))}</p>` : ""}
    ${r.checking
      ? "<p>Status dicek otomatis. Transaksi baru tetap bisa dijalankan kapan saja.</p>":""}
    <p>Selesai · ${esc((r.completedStages||[]).filter(Boolean).join(", ")||"—")}</p>
    <p>Tahap terakhir · ${esc(r.stage||"belum terverifikasi")}</p>
    ${r.leftover?.closeTokenRaw ? `<p>Hasil close sebelum swap · ${esc(r.leftover.closeTokenRaw)} unit mentah token. Cek saldo terkini.</p>` :
      `<p>Sisa eksposur · ${esc(r.leftover?JSON.stringify(r.leftover):"cek saldo dan posisi")}</p>`}
    ${(r.hashes||[]).map(h=>`<code>${esc(h)}</code>`).join("")||"<p>Hash belum tersedia</p>"}
    ${r.ruleOnly?"<p>Periksa posisi lalu kelola rule Auto secara manual.</p>":r.locked?"<p>Tunggu hasil server.</p>":
      `<button data-resolve="${i}">Bersihkan catatan</button>`}
  </article>`).join("")+history;
  panel.querySelectorAll("[data-resolve]").forEach(save=>{
    const r=data.items[+save.dataset.resolve];
    save.onclick=async()=>{
      save.disabled=true;
      try {
        await control("/api/execution/reconcile",{operationId:r.operationId,verified:true},r.chain);
        await showAttention();
        if (state.wallet) loadPortfolio(true);
      } catch(e) {save.disabled=false;alert(e.message);}
    };
  });
}
function initDesk() {
  document.querySelectorAll("[data-dismiss]").forEach(b=>b.onclick=()=>b.closest("dialog").close());
  $("#notice").onclick=$("#attentionBtn").onclick=showAttention;
  $("#pauseAll").onclick=async()=>{
    $("#pauseAll").disabled=true;
    try {await control("/api/auto/pause-all",{paused:!desk.paused});}
    catch(e){toast(e.message);}
    await syncDesk();
  };
  $("#rangeFilter").onclick=e=>{
    const btn=e.target.closest("[data-filter]");
    if (!btn) return;
    desk.filter=btn.dataset.filter;
    document.querySelectorAll("[data-filter]").forEach(b=>b.setAttribute("aria-pressed",String(b===btn)));
    renderPortfolio();
  };
  syncDesk();
  setInterval(()=>{if(!document.hidden && !desk.submitting) syncDesk();},5000);
}
// The range an open will use, in words. An empty field means the server falls back to the configured one.
const rangeWords = (top, bottom) => `${Math.abs(+top) ? `−${Math.abs(+top)}%` : "harga sekarang"} → −${Math.abs(+bottom)}%`;
// How far below its start this opens, when that is shallower than the limit in Settings (core/range_guard.py checks opens again).
function narrowDepth(action, body, row) {
  const pos=posCfg(), least=Number(pos.minRangePct)||0;
  const usual=Math.abs(pos.rangeBottomPct||60)-Math.abs(pos.rangeTopPct||0);
  let depth=null;
  if (action==="open") depth=Math.abs(body.bottom||pos.rangeBottomPct||60)-Math.abs(body.top??pos.rangeTopPct??0);
  else if (action==="reenter" && row && row.kind!=="tight" && row.posCount>1 && row.widthPct>0) depth=row.widthPct/(1+row.widthPct/100);
  return depth!=null && depth<Math.min(least,usual)-1e-9 ? depth : null;
}
async function confirmLive(action,body,summary="") {
  const dialog=$("#liveReview"), sign=$("#signOff"), row=rowOf(body.id);
  const swap=action==="swap" && sw.last?.ok && Date.now()-sw.quotedAt<=15000 && sw.token===body.token && sw.pct===body.pct && sw.slip===body.slippage ? sw.last:null;
  const capital=toNum(body.usd??body.depositUsd??row?.valueUsd??swap?.inUsd);
  const gas=toNum(swap?.kyber?.gasUsd??body.gasUsd??row?.gasUsd);
  const cfg=state.cfg?.cfg?.trade||{};
  const bnb=chainId()==="bnb";
  const quoteOnly=bnb && ["swap","cleanup"].includes(action);
  const loss=Number(body.maxloss??cfg.maxLossPct);
  const slip=chainId()==="solana" ? Math.min(3,loss>0?loss:3) : Number(body.slippage??(bnb||inkLike()?cfg.slippagePct:1)??1);
  const sells=["swap","closeswap","reenter","cleanup"].includes(action);
  const max=sells && !quoteOnly && loss>0 ? loss : null;
  const pickedAuto=presetsOf()[body.autoPreset]||body.autoPreset;
  const labels=[...(pickedAuto?[["Auto",pickedAuto]]:[]),["Modal",Number.isFinite(capital)?fmtUsd(capital):body.pct?body.pct+"% saldo":"Belum tersedia"],
    ["Estimasi gas",Number.isFinite(gas)?fmtUsd(gas):"Belum tersedia"],
    ["Batas rugi swap",max?max+"% per tahap termasuk slippage":quoteOnly?"Hanya terhadap quote":"—"],
    ["Slippage",sells?slip+"%":"Sesuai executor"]];
  if (action==="open") {
    const pos=posCfg();
    labels.unshift(["Range",rangeWords(body.top??pos.rangeTopPct??0, body.bottom||pos.rangeBottomPct||60)],["Slice",String(body.slices||pos.ladderSlices||5)]);
  }
  const narrow=narrowDepth(action,body,row), pct1=v=>Number(v).toLocaleString("id-ID",{maximumFractionDigits:1})+"%";
  if (action==="reenter" && narrow!=null) labels.unshift(["Range",`sama kayak sekarang, lebar cuma ${pct1(narrow)}`]);
  $("#liveDetails").innerHTML=`<h2>${esc(chainMeta().name)} / ${esc(action)}</h2>
    <p>${esc(body.symbol||body.token||body.pool||body.id||"Wallet")} · ${esc(short(trade.info.wallet))}</p>
    <p class="liveNote${action==="open" ? " warn" : ""}">${esc(summary)}</p>
    <dl>${labels.map(([k,v])=>`<div><dt>${k}</dt><dd>${esc(v)}</dd></div>`).join("")}</dl>
    <p>Batas swap tidak mencakup gas, IL, atau perubahan harga selama beberapa transaksi.</p>`;
  const invalid=sells && (!(slip>0 && slip<=5) || (max && slip>max));
  sign.disabled=invalid || narrow!=null;
  sign.textContent=action==="reenter" ? "Re-entry · tutup, swap, buka ulang" :
    action==="closeswap" ? "Close + Swap · tanpa buka ulang" : "Kirim transaksi · "+chainMeta().name;
  $("#checklist").textContent=invalid?"Slippage melebihi batas":"";
  if (narrow!=null && !invalid) {
    $("#checklist").innerHTML=`<label class="narrow-ok"><input type="checkbox" id="narrowOk"><span><b class="neg">Range sempit: cuma ${pct1(narrow)}.</b> Kalau harga turun lebih dari itu, semua modal jadi token. Centang kalau memang sengaja.</span></label>`;
    $("#narrowOk").onchange=e=>{ sign.disabled=!e.target.checked; };
  }
  return new Promise((resolve,reject)=>{
    let confirmed=false;
    dialog.onclose=()=>{ if (!confirmed && !dialog.open) reject(Error("Dibatalkan")); };   // open: the event belongs to an earlier dialog
    sign.onclick=()=>{
      if (narrow!=null && action==="open") body.narrowOk=Math.abs(body.bottom||posCfg().rangeBottomPct||60);
      confirmed=true;dialog.close();resolve();
    };
    dialog.showModal();
  });
}
function kindChip(p) {
  if (p.kind === "ask") return `<span class="kchip ask" title="Hasil flip: token-only di atas harga">ask${p.posCount > 1 ? " " + p.posCount : ""}${p.rebalances ? " · ↻" + p.rebalances : ""}</span>`;
  if (p.kind === "ladder" || p.posCount > 1) return `<span class="kchip">ladder ${p.posCount}</span>`;
  const w = p.widthPct != null ? " " + p.widthPct.toFixed(p.widthPct < 10 ? 1 : 0) + "%" : "";
  return `<span class="kchip tight">${p.kind === "tight" ? "tight" : "range"}${w}${p.rebalances ? " · ↻" + p.rebalances : ""}</span>`;
}
let _ovLoadedAt = 0;
function loadAllOverview() {
  const el = $("#allOverview");
  if (!el || Date.now() - _ovLoadedAt < 25000) return;
  _ovLoadedAt = Date.now();
  getJson("/api/overview", null, 20000).then(ov => {
    if (!ov || !ov.byChain || !$("#allOverview")) return;
    const pills = ["elysium", "rh", "solana", "bnb", "ink", "xlayer"].map(cid => {
      const c = ov.byChain[cid] || (ov.moreChains || {})[cid] || {};
      const act = window.__lpChain === cid ? "active" : "";
      return `<button class="ov-pill ${act}" onclick="window.__lpSwitchChain && window.__lpSwitchChain('${cid}')" title="Pindah ke ${esc(c.name || cid)}">${esc(c.icon || "")} <b>${esc(c.short || cid.toUpperCase())}</b> ${c.count || 0} pos · ${fmtUsd(c.netUsd || 0)}</button>`;
    }).join(" ");
    el.classList.remove("hidden");
    const capInfo = ov.totalWalletUsd != null
      ? `<span>idle <b>${fmtUsd(ov.totalWalletUsd)}</b> <span class="muted">(${ov.deployedPct ?? 0}% deployed)</span></span>`
      : "";
    el.innerHTML = `<span class="muted">🌐 <b>ALL 6 CHAINS</b></span>
      <span>posisi <b>${fmtUsd(ov.totalNetUsd)}</b> (${ov.totalPosCount || 0})</span>
      <span>fees <b class="pos">${fmtUsd(ov.totalFeesUsd)}</b></span>
      <span>PnL <b class="${cls(ov.totalPnlUsd)}">${ov.totalPnlUsd > 0 ? "+" : ""}${fmtUsd(ov.totalPnlUsd)}</b></span>
      ${capInfo}
      <span class="spacer"></span>${pills}`;
  }).catch(() => {});
}
function renderRiskRadar(pf) {
  const el = $("#pfRadar");
  if (!el) return;
  const rules = (pf.auto && pf.auto.rules) || {};
  const alerts = [];
  for (const p of pf.rows || []) {
    const a = rules[p.id] || {};
    const name = posName(p);
    if (p.state === "below") alerts.push(`<span class="rchip">🔴 <b>${esc(name)}</b> keluar range bawah</span>`);
    else if (p.state === "above" && (p.posCount || 1) <= 1) alerts.push(`<span class="rchip warn">🟠 <b>${esc(name)}</b> di atas range (fee stop)</span>`);
    else if (p.edgePct != null && p.edgePct <= 5) alerts.push(`<span class="rchip warn">⚡ <b>${esc(name)}</b> mepet tepi (${p.edgePct.toFixed(1)}%)</span>`);
    if (p.poolFeeDay24h != null && p.poolFeeDay24h < 2) {
      alerts.push(`<span class="rchip warn">📉 <b>${esc(name)}</b> pool sepi (${p.poolFeeDay24h.toFixed(1)}%/d)</span>`);
    } else if (p.poolFeeDay1h != null && p.poolFeeDay1h < 1) {
      alerts.push(`<span class="rchip warn">📉 <b>${esc(name)}</b> 1h sepi (${p.poolFeeDay1h.toFixed(1)}%/d)</span>`);
    }
    for (const ev of (p.events || [])) {
      alerts.push(`<span class="rchip ${ev.kind === "close" ? "" : "warn"}">⚠ <b>${esc(name)}</b>: ${esc(ev.msg)}</span>`);
    }
    if (a.status === "armed" && a.trailStopPct != null && p.pnlPct != null && (p.pnlPct - a.trailStopPct) <= 1.5) {
      alerts.push(`<span class="rchip warn">📈 <b>${esc(name)}</b> trailing stop ${fmtPct(a.trailStopPct, 1, true)} (jarak ${(p.pnlPct - a.trailStopPct).toFixed(1)}%)</span>`);
    }
  }
  el.classList.toggle("hidden", !alerts.length);
  el.innerHTML = alerts.length ? `<b>🚨 Risk Radar (${alerts.length})</b> ` + alerts.slice(0, 6).join(" ") : "";
}
function renderPortfolio() {
  const pf = state.pf;
  if (!pf) return;
  paintRPC();
  loadAllOverview();
  if (pf.error) { $("#pfEmpty").classList.remove("hidden"); $("#pfEmpty").textContent = "Gagal baca: " + pf.error + " (dicoba lagi otomatis)"; $("#positions tbody").innerHTML = ""; $("#pfCards").innerHTML = ""; return; }
  const pnlPct = pf.depositUsd ? pf.pnlUsd / pf.depositUsd * 100 : null, b = pf.balances || {};
  const g = autoGlobal();
  const armed = Object.values((pf.auto && pf.auto.rules) || {}).filter(r => r.status === "armed").length;
  const warn = pf.stale ? `<span class="warn">⚠ refresh gagal (${esc(pf.stale)}), ini data terakhir</span>`
    : pf.partial ? `<span class="warn" title="${esc((pf.warnings || []).join("\n"))}">⚠ sebagian posisi gagal dibaca, auto nunggu baca berikutnya</span>` : "";
  const qSym = b.quoteSymbol || "USDC", nSym = b.nativeSymbol || chainMeta().native || "HYPE";
  const walletLine = chainId() === "solana"
    ? `${b.hype != null ? Number(b.hype).toFixed(4) : "--"} SOL${b.usdc ? " · " + Number(b.usdc).toFixed(2) + " USDC" : ""}`
    : `${b.usdc != null ? Number(b.usdc).toFixed(2) : "--"} ${esc(qSym)} · ${b.hype != null ? Number(b.hype).toFixed(4) : "--"} ${esc(nSym)}${b.whype ? " · " + Number(b.whype).toFixed(4) + " W" + esc(nSym) : ""}`;
  $("#pfSummary").innerHTML = `<span>nilai <b>${mU(pf.valueUsd)}</b>${pf.valueHype != null ? ` <span class="muted">${fmtEth(pf.valueHype)}</span>` : ""}</span>
    <span>fees unclaimed <b class="pos">${mU(pf.feesUsd)}</b></span>
    <span>PnL <b class="big ${cls(pf.pnlUsd)}">${pf.pnlUsd > 0 ? "+" : ""}${mU(pf.pnlUsd)}</b> <span class="${cls(pnlPct)}">${fmtPct(pnlPct, 2, true)}</span></span>
    <span>deposit <b>${mU(pf.depositUsd)}</b></span>
    <span>wallet <b>${walletLine}</b></span>
    <span><button class="btn mini" id="autoCfg" title="Batas auto, rule yang nyala, dan log">⚙ Auto</button> <button class="btn mini ${g.paused ? "danger" : ""}" id="autoPause" title="Jeda / lanjutkan semua rule auto">${g.paused ? "▶ lanjutkan auto" : `⏸ jeda auto (${armed} nyala)`}</button></span>
    <span class="muted">dicek ${new Date((pf.t || Date.now() / 1000) * 1000).toLocaleTimeString()}</span>${warn}`;
  renderRiskRadar(pf);
  window.ClosedNote?.paint(pf);
  const lefts = pf.leftovers || [];
  $("#pfLeft").classList.toggle("hidden", !lefts.length);
  $("#pfLeft").innerHTML = lefts.length ? `<span class="muted">💩 token sisa dari close:</span> ` + lefts.map(l =>
    `<span class="${l.status === "failed" ? "neg" : ["done", "gone"].includes(l.status) ? "muted" : "warn"}">${esc(tokLbl(l))}: ${esc(l.msg || l.status)}</span>`).join(" · ")
    + (lefts.some(l => l.status === "failed") ? ` · <span class="muted">pakai Cleanup</span>` : "") : "";
  const ap = $("#autoPause");
  if (ap) ap.onclick = () => setAutoGlobal({ paused: !g.paused });
  if ($("#autoCfg")) $("#autoCfg").onclick = openAutoSettings;
  $("#pfEmpty").classList.toggle("hidden", (pf.rows || []).length > 0);
  if (!(pf.rows || []).length) $("#pfEmpty").textContent = chainId() === "solana" ? "Nggak ada posisi Meteora DLMM terbuka di wallet ini." : "Nggak ada posisi v3/v4 terbuka di wallet ini.";
  const cards = [];
  const fmtPosId = id => { const s = String(id || ""); return s.length > 14 ? short(s) : "#" + s; };
  const rulesMap = (pf.auto && pf.auto.rules) || {};
  const filtered=(pf.rows || []).filter(p=>matchesPosition(p,rulesMap));
  if (window.Phone?.picked && desk.filter === "all" && !filtered.some(p => p.id === window.Phone.picked)) {
    window.Phone.picked = null;
    window.Phone.syncFocus?.();
  }
  $("#matched").textContent=filtered.length+" / "+(pf.rows||[]).length;
  if (!filtered.length && pf.rows?.length) {
    $("#pfEmpty").classList.remove("hidden");
    $("#pfEmpty").textContent="Tidak ada posisi yang cocok.";
  }
  $("#positions tbody").innerHTML = filtered.map(p => {
    const ev = p.events || [];
    const exit = ev.find(e => e.kind === "close"), alerts = ev.filter(e => e.kind === "alert").map(e => e.msg);
    const status = exit ? `<span class="badge WAIT">EXIT</span> <span class="neg">${esc(exit.msg)}</span>`
      : alerts.length ? `<span class="badge CAREFUL">ALERT</span> <span class="warn">${esc(alerts.join(" · "))}</span>`
      : p.state === "in" || p.state === "gap" ? `<span class="badge OPEN">OK</span> <span class="muted">${p.state === "in" ? "in range, dapet fee" : "di celah slice"}</span>`
      : p.posCount > 1 && p.state === "above" ? `<span class="badge OPEN">OK</span> <span class="muted">nunggu harga turun ke ladder</span>`
      : `<span class="badge CAREFUL">OOR</span> <span class="warn">${p.state === "above" ? "di atas range, fee berhenti" : "di bawah range, pegang token"}</span>`;
    const pg = pingOf(p.pool), busy = state.busy[p.id] || locked(), note = state.note[p.id];
    const head = `${esc(p.symbol)}${p.ofPool > 1 ? `<span class="nth">#${p.nth}</span>` : ""}${qchip(p)}${kindChip(p)}${pg ? `<span class="rank">📡#${pg.rank}</span>` : ""}`;
    const firstId = p.positions[0].tokenId, lastId = p.positions[p.positions.length - 1].tokenId;
    const idLabel = chainId() === "solana"
      ? `DLMM ${fmtPosId(firstId)}${p.posCount > 1 ? ` (+${p.posCount - 1}) · ${p.inRangeCount}/${p.posCount} in range` : ""}`
      : `NFT ${fmtPosId(firstId)}${p.posCount > 1 ? "–" + lastId + " · " + p.inRangeCount + "/" + p.posCount + " in range" : ""}`;
    const sub = `${idLabel} · ${age(p.heldHours)}${p.lpFeePct != null ? " · fee " + p.lpFeePct + "%" : ""}`;
    const poolRow = (state.data && state.data.rows || []).find(x => x.pool && p.pool && x.pool.toLowerCase() === p.pool.toLowerCase());
    const d24 = toNum(p.poolFeeDay24h != null ? p.poolFeeDay24h : (poolRow && poolRow.feePctDay ? poolRow.feePctDay["24h"] : null));
    const d1 = toNum(p.poolFeeDay1h != null ? p.poolFeeDay1h : (poolRow && poolRow.feePctDay ? poolRow.feePctDay["1h"] : null));
    const hasD24 = isFinite(d24), hasD1 = isFinite(d1);
    const apy24 = hasD24 ? (isFinite(toNum(p.poolApy24h)) ? toNum(p.poolApy24h) : d24 * 365) : NaN;
    const v24 = p.poolVol24h != null ? p.poolVol24h : (poolRow && poolRow.volUsd ? poolRow.volUsd["24h"] : null);
    const tvl = p.poolTvlUsd != null ? p.poolTvlUsd : (poolRow ? poolRow.tvlUsd : null);
    const apyRef = hasD24 ? d24 : (hasD1 ? d1 : null);
    const apyCls = apyRef == null ? "muted" : apyRef >= 4 ? "pos" : apyRef >= 1 ? "warn" : "neg";
    const fmtApy = v => !isFinite(v) ? "--" : (v >= 1000 ? Math.round(v).toLocaleString() : v.toFixed(0)) + "% APY";
    const apyTip = `Real-time pool yield · 24h: ${hasD24 ? d24.toFixed(2) + "%/hari (" + fmtApy(apy24) + ")" : "--"} · 1h: ${hasD1 ? d1.toFixed(2) + "%/hari" : "--"}${v24 != null ? " · Vol 24h " + fmtUsd(v24) : ""}${tvl != null ? " · TVL " + fmtUsd(tvl) : ""}`;
    const apyLine = (hasD24 || hasD1)
      ? `<span class="sub" title="${esc(apyTip)}">pool 24h <b class="${apyCls}">${hasD24 ? d24.toFixed(2) + "%/d" : "--"}</b>${isFinite(apy24) ? ` <span class="muted">(${fmtApy(apy24)})</span>` : ""}${hasD1 ? ` · 1h <b class="${d1 >= 4 ? "pos" : d1 >= 1 ? "warn" : "neg"}">${d1.toFixed(2)}%/d</b>` : ""}</span>`
      : "";
    const realLine = p.realizedDayPct != null
      ? `<span class="sub">earned <b class="${p.realizedDayPct >= 4 ? "pos" : p.realizedDayPct >= 1 ? "warn" : "muted"}">${p.realizedDayPct.toFixed(2)}%/d</b>${p.breakevenHours != null ? ` · <span class="warn" title="Perkiraan jam fee menutup IL/loss saat ini">BE ≈ ${p.breakevenHours < 48 ? p.breakevenHours.toFixed(1) + "h" : (p.breakevenHours / 24).toFixed(1) + "d"}</span>` : ""}</span>`
      : "";
    const dep = `${p.depositEst ? "≈" : ""}${mU(p.depositUsd)}`;
    const pnl = `<span class="big ${cls(p.pnlUsd)}">${p.pnlUsd > 0 ? "+" : ""}${mU(p.pnlUsd)}</span><span class="sub"><span class="${cls(p.pnlPct)}">${fmtPct(p.pnlPct, 2, true)}</span> · ${mAlt(p.pnlUsd)}</span>
      <span class="sub">nilai ${mU(p.valueUsd)} · fee <span class="pos">${mU(p.feesUsd)}</span>${stakeSaid(p)}${p.claimedUsd ? ` · claimed ${mU(p.claimedUsd)}` : ""} · deposit <span ${p.depositEst ? `title="Posisi ini tidak dibuka dari terminal: deposit dihitung dari likuiditas seolah satu sisi, jadi bisa kegedean."` : ""}>${dep}</span></span>${realLine}`;
    const dis = busy ? "disabled" : "";
    const btns = `<button class="btn ${exit ? "danger" : ""}" data-act="close" data-id="${p.id}" ${dis}>${exit ? "Exit → close" : "Close"}</button>
      <button class="btn" data-act="claim" data-id="${p.id}" ${p.feesUsd > 0 && !busy ? "" : "disabled"}>Claim</button>
      <button class="btn" data-act="swap" data-id="${p.id}" ${dis} title="Close + jual token ke ${inkLike() ? swapTo(p) : esc(p.quoteSymbol)}">Close+swap</button>
      <button class="btn ${state.depthOpen[p.id] ? "on" : ""}" data-act="depth" data-id="${p.id}" title="Liquidity depth pool di sekitar posisi ini">📊 Depth</button>
      <button class="btn go" data-act="reenter" data-id="${p.id}" ${dis} title="Close + jual token ke ${esc(p.quoteSymbol)} + buka lagi range yang sama (${esc(p.quoteSymbol)} saja) di harga sekarang">Re-entry</button>${flipBtn(p, dis)}`;
    const res = busy ? `<div class="res rowres muted">⏳ ${esc(busy)}</div>` : note ? `<div class="res rowres ${note.ok ? "" : "neg"}">${note.html}</div>` : "";
    const rRule = rulesMap[p.id];
    const mobAutoLbl = rRule && rRule.status === "armed" ? "⚙ Auto rules · nyala ▾" : "⚙ Auto rules (off) ▾";
    const isPicked = window.Phone?.picked === p.id;
    if (isPicked) {
      const slabTone = p.pnlUsd > 0 ? "up" : p.pnlUsd < 0 ? "down" : "";
      const slabTags = [p.kind === "tight" && "tight", p.kind === "ask" && "ask", p.staked && "di-stake", pg && `PING #${pg.rank}`].filter(Boolean);
      const watchLine = stopWatch(p, rRule || {}, g) || `<div class="stopline off"><b>Tanpa stop loss.</b> Pasang lewat Atur.</div>`;
      const bellLine = alertWatch(rRule || {}, g);
      const resumeBtn = (rRule && (rRule.status === "failed" || rRule.status === "attention"))
        ? `<button class="btn pos-resume" data-act="resume" data-id="${p.id}">${rRule.status === "failed" ? "Coba lagi auto" : "Sudah dicek, lanjutkan auto"}</button>` : "";
      const pnlPctTxt = isFinite(toNum(p.pnlPct)) ? fmtPct(p.pnlPct, 2, true) : "";
      const subActs = `<button class="btn" data-act="reenter" data-id="${p.id}" ${dis} title="Close + jual token ke ${esc(p.quoteSymbol)} + buka lagi range yang sama (${esc(p.quoteSymbol)} saja) di harga sekarang">Re-entry</button>
        <button class="btn ${state.depthOpen[p.id] ? "on" : ""}" data-act="depth" data-id="${p.id}" title="Liquidity depth pool di sekitar posisi ini">Depth</button>${flipBtn(p, dis)}`;
      cards.push(`<div class="lcard picked">
        <header class="sk-hero pos-slab ${slabTone}">
          <div class="sk-head"><h1>${esc(p.symbol)} <i>/ ${esc(p.quoteSymbol)}${p.ofPool > 1 ? ` #${p.nth}` : ""}</i></h1>${slabTags.length ? `<span class="sk-chip">${esc(slabTags.join(" · "))}</span>` : ""}</div>
          <div class="pos-slab-sub">${esc(sub)}</div>
          <div class="sk-lab">PnL posisi${pnlPctTxt ? ` · ${pnlPctTxt}` : ""}</div>
          <div class="sk-num">${p.pnlUsd > 0 ? "+" : ""}${mU(p.pnlUsd)}</div>
          <div class="sk-stats"><div><small>Nilai</small><b>${mU(p.valueUsd)}</b></div><div><small>Deposit</small><b>${dep}</b></div><div><small>Fee</small><b>${mU(p.feesUsd)}</b></div></div>
        </header>
        <section class="sk-card pos-sec pos-range"><div class="pos-sec-head"><span>Range posisi</span><div class="lc3">${status}</div></div>${rangeStrip(p, true)}</section>
        <section class="sk-card pos-sec pos-fee">${breakdown(p, true)}${realLine ? `<div class="pos-meta">${realLine}</div>` : ""}</section>
        <section class="sk-card pos-sec pos-act">${watchLine}${bellLine ? `<div class="ph-bell">${bellLine}</div>` : ""}${resumeBtn}
          <div class="lbtns">
            <button class="btn danger" data-act="swap" data-id="${p.id}" ${dis} title="Close + jual token ke ${inkLike() ? swapTo(p) : esc(p.quoteSymbol)}">Tutup + jual</button>
            <button class="btn danger" data-act="close" data-id="${p.id}" ${dis}>${exit ? "Exit → tutup" : "Tutup"}</button>
            <button class="btn" data-act="claim" data-id="${p.id}" ${p.feesUsd > 0 && !busy ? "" : "disabled"}>Claim</button>
            <button class="btn" data-act="auto" data-id="${p.id}">Atur</button>
          </div>${res}${state.depthOpen[p.id] ? depthBox(p) : ""}
          <details class="pos-sub"${state.depthOpen[p.id] ? " open" : ""}><summary>Aksi lain &amp; info pool</summary>
            <div class="lbtns pos-sub-btns">${subActs}</div>
            <div class="pos-info"><span>Mcap <b>${mcapFmt(p.mcapUsd)}</b></span>${apyLine ? `<span>${apyLine}</span>` : ""}<a href="${poolUrl(p.pool)}" target="_blank" rel="noopener">Lihat pool ↗</a></div>
            <div class="pos-auto-wrap">${autoCell(p)}</div>
          </details>
        </section>
      </div>`);
    } else {
      cards.push(`<div class="lcard"><div class="lc1"><div><b class="psym">${head}</b><div class="sub">${sub}</div>${apyLine}${realLine}</div>
        <div class="r"><div class="pnlbig ${cls(p.pnlUsd)}">${p.pnlUsd > 0 ? "+" : ""}${mU(p.pnlUsd)}</div><div class="sub"><span class="${cls(p.pnlPct)}">${fmtPct(p.pnlPct, 2, true)}</span></div></div></div>
        <div class="lc2"><span><small>nilai</small>${mU(p.valueUsd)}</span><span><small>fee</small>${mU(p.feesUsd)}</span><span><small>deposit</small>${dep}</span><span><small>mcap</small>${mcapFmt(p.mcapUsd)}</span></div>
        ${rangeStrip(p)}${breakdown(p)}${depthBox(p)}<div class="lc3">${status}</div>${stopWatch(p, rRule || {}, g)}<div class="lbtns">${btns}</div>${res}<details class="mob-auto"><summary>${mobAutoLbl}</summary>${autoCell(p)}</details></div>`);
    }
    return `<tr class="${busy ? "busy" : ""}"><td><span class="sym">${head}</span><span class="sub">${sub}</span>${apyLine}</td><td class="r">${pnl}${breakdown(p)}</td><td>${rangeStrip(p)}</td><td>${status}</td>
      <td>${btns}${res}${autoCell(p)}<a href="${poolUrl(p.pool)}" target="_blank" rel="noopener">dex ↗</a></td></tr>
      ${state.depthOpen[p.id] ? `<tr class="depthrow"><td colspan="5">${depthBox(p)}</td></tr>` : ""}`;
  }).join("");
  $("#pfCards").innerHTML = cards.join("");
  for (const id of Object.keys(state.note)) if (!rowOf(id)) delete state.note[id];
  const seen = store.get("seenAlerts", {});
  for (const p of pf.rows) for (const e of p.events || []) {
    const k = p.id + "|" + e.rule;
    if (!seen[k]) { seen[k] = Date.now(); notify(`${e.kind === "close" ? "🔴 EXIT" : "⚠️ ALERT"} ${posName(p)}`, e.msg); }
  }
  for (const k of Object.keys(seen)) if (Date.now() - seen[k] > 3 * 864e5) delete seen[k];
  store.set("seenAlerts", seen);
  const x = pf.exitsCfg || {};
  $("#pfRules").textContent = `Satu baris = satu pembukaan (ladder atau satu range). Dua posisi di pool yang sama tetap dua baris, PnL dan rule auto-nya sendiri-sendiri. `
    + `Alert: PnL ≤ ${x.alertAtPnlPct ?? "off"}% · 1/3 bawah ladder ${x.alertBottomThirdOfRange ? "on" : "off"} · lewat semua slice ${x.alertFullyConverted ? "on" : "off"}. `
    + `Deposit: yang dicatat terminal saat buka; posisi dari luar terminal dihitung dari likuiditas (≈).`;
}

// ---------- 📡 activity (what the server is doing, step by step) ----------
// Bottom-right real-time Activity drawer: shows EVERY live trade execution (with streaming steps)
// AND active background loading tasks (pool scans, portfolio syncs, auto-rule checks) across all chains.
const activity = {
  data: null, timer: null, tickTimer: null, open: store.get("actOpen", true) && !narrow(), lastId: null,
  kick() { clearTimeout(this.timer); this.timer = setTimeout(() => this.load(), 250); },
  _syncTicker() {
    const d = this.data || {};
    const live = (d.running || 0) > 0 || (d.tasks || []).length > 0;
    if (live && !this.tickTimer) {
      this.tickTimer = setInterval(() => { if (!document.hidden && this.data) this.paint(); }, 1000);
    } else if (!live && this.tickTimer) {
      clearInterval(this.tickTimer);
      this.tickTimer = null;
    }
  },
  async load() {
    clearTimeout(this.timer);
    if (document.hidden) return;                 // a sleeping tab loses its requests; visibilitychange resumes
    try {
      this.data = await getJson("/api/activity?scope=all", null, 8000);
      const top = (this.data.items || [])[0];
      if (top && this.lastId !== null && top.id !== this.lastId && !this.open && !narrow()) {
        this.open = true;
        store.set("actOpen", true);
      }
      if (top) this.lastId = top.id; else if (this.lastId === null) this.lastId = 0;
      this.paint();
      this._syncTicker();
    } catch (e) {}
    const d = this.data || {};
    const live = (d.running || 0) > 0 || (d.tasks || []).length > 0;
    this.timer = setTimeout(() => this.load(), live ? 800 : 3500);
  },
  async clear() {
    try {
      this.data = await trade.call("/api/activity/clear", {});
      this.paint();
      this._syncTicker();
    } catch (e) { alert("Gagal: " + e.message); }
  },
  paint() {
    const el = $("#actPanel"), d = this.data;
    if (!el || !d) return;
    const items = (d.items || []).slice(0, 10);
    const tasks = (d.tasks || []).slice(0, 8);
    el.classList.remove("hidden");
    const icon = a => a.status === "running" ? `<span class="spin">⏳</span>`
      : ({ done: `<span class="pos">✓</span>`, simulated: "🧪", failed: `<span class="neg">✗</span>`, noop: `<span class="muted">·</span>` }[a.status] || "·");
    const now = Date.now() / 1000;
    const ago = t => { const s = Math.max(0, Math.round(now - t)); return s < 60 ? s + "s" : s < 3600 ? Math.round(s / 60) + "m" : s < 86400 ? Math.round(s / 3600) + "j" : Math.round(s / 86400) + "h"; };
    const dur = s => Math.max(0, Math.round(now - s)) + "s";
    const itemDur = a => Math.max(0, Math.round((a.endedAt || now) - a.startedAt)) + "s";
    const tone = x => x.ok === false || /gagal|revert|error|batal|timeout/i.test(x.msg) ? "neg" : x.ok === true || /: masuk \d|lolos|✓|confirmed|masuk on-chain/i.test(x.msg) ? "pos" : "";
    const running = d.running || 0;
    const loading = tasks.length;
    const isLive = running > 0 || loading > 0;
    el.classList.toggle("open", !!this.open);
    el.classList.toggle("busy", running > 0);
    const badgeTxt = running && loading
      ? `${running} eksekusi · ${loading} loading`
      : running ? `${running} eksekusi jalan`
      : loading ? `${loading} loading…`
      : items.length ? "selesai" : "idle";
    const hasFinished = items.some(x => x.status !== "running");
    const dot = isLive ? `<span class="actdot live"></span>` : `<span class="actdot"></span>`;
    const head = `<div class="acth ${isLive ? "live" : ""}"><span data-acttoggle>${dot}<b>Aktivitas</b> <span class="${running ? "warn" : loading ? "accent" : "muted"}">${badgeTxt}</span></span>
      <span class="spacer" data-acttoggle></span>${hasFinished ? `<button class="linkbtn" data-actclear title="Hapus riwayat yang sudah selesai">hapus</button>` : ""}
      <button class="linkbtn" data-acttoggle>${this.open ? "▾" : "▸"}</button></div>`;
    if (!this.open) {
      el.innerHTML = head;
      return;
    }
    const taskHtml = tasks.length ? `<div class="actsec">SEDANG LOADING (LIVE)</div>` + tasks.map(t => `
      <div class="actitem loading">
        <div class="actt"><span class="spin">⏳</span> <b>${esc(t.label)}</b> <span class="kchip">${esc(t.kind || "sync")}</span>
          <span class="spacer"></span><span class="muted">${dur(t.startedAt)}</span></div>
        ${t.detail ? `<div class="acts1 muted">${esc(t.detail)}</div>` : ""}
      </div>`).join("") : "";
    const execHtml = items.length ? (tasks.length ? `<div class="actsec">EKSEKUSI &amp; RIWAYAT</div>` : "") + items.map(a => `
      <div class="actitem ${a.status}"><div class="actt">${icon(a)} <b>${esc(a.title)}</b>${a.auto ? ` <span class="kchip">auto</span>` : ""}${a.practice ? ` <span class="kchip">practice</span>` : ""}
        <span class="spacer"></span><span class="muted" title="${new Date(a.startedAt * 1000).toLocaleString()}">${a.status === "running" ? itemDur(a) + " · live" : itemDur(a) + " · " + ago(a.endedAt || a.startedAt) + " lalu"}</span></div>
        ${a.status === "running" && !(a.steps || []).length ? `<div class="acts1 muted">Menghubungi executor…</div>` : ""}
        ${(a.steps || []).slice(a.status === "running" ? -12 : -8).map(x => `<div class="acts1 ${tone(x)}">${tone(x) === "pos" ? "✓ " : ""}${esc(x.msg)}${x.hash ? " " + txLink(x.hash) : ""}</div>`).join("")}
        ${a.result && a.result.error ? `<div class="acts1 neg">${esc(a.result.error)} <button class="linkbtn" data-backlog>buka backlog</button></div>` : a.result && a.result.note ? `<div class="acts1 muted">${esc(a.result.note)}</div>` : ""}
      </div>`).join("") : "";
    const emptyHtml = !tasks.length && !items.length
      ? `<div class="actempty muted">Belum ada eksekusi atau loading aktif. Scan pool, sync portfolio, dan eksekusi trade akan tampil real-time di sini.</div>` : "";
    el.innerHTML = head + `<div class="actlist">${taskHtml}${execHtml}${emptyHtml}</div>`;
  },
};
document.addEventListener("click", e => {
  if (e.target.closest("[data-actclear]")) return activity.clear();
  if (!e.target.closest("[data-acttoggle]")) return;
  activity.open = !activity.open;
  store.set("actOpen", activity.open);
  activity.paint();
});

// ---------- 🔁 swap: sell a wallet token like on KyberSwap / Uniswap ----------
// The server quotes KyberSwap (aggregator across every DEX on Elysium); the executor compares it with the
// Uniswap pools and fills at the better one, at the quote minus the slippage you pick, or reverts.
const sw = { tokens: [], token: null, pct: 100, slip: 1, seq: 0, timer: null, info: null };
// Where the sale goes, from the server's "via → token" label, so the dialog names what the executor really buys.
const swVia = () => String(sw.info?.swapLabel || "KyberSwap → USDC").split(" → ");
const swTo = () => swVia()[1];
const swFixed = () => ["solana", "rh"].includes(chainId());      // these executors only take max loss, no slippage
const swLoss = () => Number(state.cfg?.cfg?.trade?.maxLossPct) || 5;
const swRules = d => ({
  solana: `Dijual ke <b>SOL</b> lewat <b>Jupiter</b>, atau pool Meteora kalau Jupiter nggak ada rute. Batal kalau hasilnya > ${swLoss()}% (max loss) di bawah harga pool.`,
  rh: `Dijual lewat pool Uniswap v4 terdalamnya, jadi hasilnya <b>USDG atau ETH</b> sesuai pool itu. Batas rugi ${swLoss()}% (max loss) di bawah harga pool.`,
  bnb: `Dijual ke <b>USDT</b> lewat <b>KyberSwap</b>. Batal kalau hasilnya di bawah quote − slippage.`,
  ink: `Dijual ke <b>USDC</b> lewat <b>KyberSwap</b>. Batal kalau hasilnya di bawah quote − slippage, atau > ${swLoss()}% (max loss) di bawah harga pasar.`,
  xlayer: `Dijual ke <b>USDT0</b> langsung lewat pool <b>Uniswap v4/v3</b>, rute paling bagus dicari otomatis. Batal kalau hasilnya di bawah quote − slippage, atau > ${swLoss()}% (max loss) di bawah harga pool.`,
})[chainId()] || `Semua token langsung dijual ke <b>USDC</b> lewat <b>KyberSwap</b> (aggregator seluruh DEX Elysium), dengan fallback pool Uniswap kalau ada.
      Transaksi batal kalau hasilnya di bawah quote − slippage, atau quote-nya > ${d.maxBelowMarketPct}% di bawah harga pool (rute rusak). Ubah default di ⚙ → Swap.`;
async function openSwap(token) {
  $("#modalCard").classList.remove("wide");
  $("#modalCard").innerHTML = `<h3>🔁 Swap</h3><p class="muted">Baca token di wallet…</p>`;
  $("#modal").classList.remove("hidden");
  let d;
  try { d = await getJson("/api/swap/tokens", null, 30000); } catch (e) { $("#modalCard").innerHTML = `<h3>🔁 Swap</h3><p class="neg">${esc(e.message)}</p><div class="acts"><button class="btn" onclick="closeModal()">Tutup</button></div>`; return; }
  if (!d.ok) { $("#modalCard").innerHTML = `<h3>🔁 Swap</h3><p class="neg">${esc(d.error)}</p><div class="acts"><button class="btn" id="swClose">Tutup</button></div>`; $("#swClose").onclick = closeModal; return; }
  sw.info = d;
  sw.tokens = (d.tokens || []).slice().sort((a, b) => (b.valueUsd || 0) - (a.valueUsd || 0));
  sw.slip = swFixed() ? Math.min(3, swLoss()) : +store.get("swapSlip", d.slippagePct || 1);
  sw.token = token || (sw.tokens[0] && sw.tokens[0].token) || null;
  sw.pct = 100;
  paintSwap();
}
function paintSwap() {
  const d = sw.info;
  const opts = sw.tokens.map(t => `<option value="${esc(t.token || t.mint || "")}" ${(t.token || t.mint) === sw.token ? "selected" : ""}>${esc(tokLbl(t))} · ${fmtNum(t.balance)} · ${t.valueUsd ? mU(t.valueUsd) : "harga ?"}</option>`).join("");
  const chip = (attr, v, cur, label) => `<button class="btn mini ${+v === +cur ? "go" : ""}" ${attr}="${v}">${label}</button>`;
  const customVal = sw.token && !sw.tokens.some(t => t.token === sw.token) ? sw.token : "";
  $("#modalCard").innerHTML = `<h3>🔁 Swap → ${esc(swTo())} <span class="muted">${d.practice ? "PRACTICE: cuma simulasi" : "LIVE · " + esc(swVia()[0])}</span></h3>
    <div class="aform">
      ${sw.tokens.length ? `<label>Token wallet <select id="swTok">${opts}</select></label>` : `<p class="muted">Belum ada sisa token dari ladder. Paste alamat kontrak (CA) shitcoin di bawah buat swap langsung ke ${esc(swTo())}.</p>`}
      <label>Atau CA token lain <input id="swCustom" value="${esc(customVal)}" placeholder="${chainId() === "solana" ? "mint Solana" : "0x…"} (opsional, untuk token di luar daftar)" spellcheck="false" autocomplete="off"></label>
      <label>Berapa <span class="swchips">${[25, 50, 75, 100].map(v => chip("data-swpct", v, sw.pct, v === 100 ? "MAX" : v + "%")).join(" ")}</span></label>
      ${swFixed() ? "" : `<label>Slippage <span class="swchips">${[0.5, 1, 3, 5, 10].map(v => chip("data-swslip", v, sw.slip, v + "%")).join(" ")}
        <input id="swSlip" value="${sw.slip}" inputmode="decimal" style="width:60px"> %</span></label>`}
    </div>
    <div id="swQuote" class="swquote muted">${sw.token ? "quote…" : "Pilih token atau paste CA buat lihat quote."}</div>
    <p class="muted small">${swRules(d)}</p>
    <div class="acts"><button class="btn go" id="swGo" ${sw.token ? "" : "disabled"}>Swap → ${esc(swTo())}</button><span class="spacer"></span><button class="btn" id="swClose">Tutup</button></div>`;
  $("#swClose").onclick = closeModal;
  if ($("#swTok")) $("#swTok").onchange = e => { sw.token = e.target.value; if ($("#swCustom")) $("#swCustom").value = ""; $("#swGo").disabled = !sw.token; quoteSwap(); };
  $("#swCustom").oninput = e => {
    const sol = chainId() === "solana", v = sol ? e.target.value.trim() : e.target.value.trim().toLowerCase();      // a mint is case-sensitive
    if ((sol ? /^[1-9A-HJ-NP-Za-km-z]{32,44}$/ : /^0x[0-9a-f]{40}$/).test(v)) { sw.token = v; $("#swGo").disabled = false; quoteSwap(true); }
    else if (!v && sw.tokens.length) { sw.token = $("#swTok") ? $("#swTok").value : sw.tokens[0].token; $("#swGo").disabled = !sw.token; quoteSwap(true); }
  };
  if ($("#swSlip")) $("#swSlip").oninput = e => { const v = parseFloat(e.target.value); if (v > 0 && v <= 50) { sw.slip = v; store.set("swapSlip", v); quoteSwap(true); } };
  $("#modalCard").querySelectorAll("[data-swpct]").forEach(b => b.onclick = () => { sw.pct = +b.dataset.swpct; paintSwap(); });
  $("#modalCard").querySelectorAll("[data-swslip]").forEach(b => b.onclick = () => { sw.slip = +b.dataset.swslip; store.set("swapSlip", sw.slip); paintSwap(); });
  $("#swGo").onclick = doSwap;
  if (sw.token) quoteSwap();
}
function quoteSwap(debounce) {
  clearTimeout(sw.timer);
  sw.seq++; sw.last=null;
  if (!sw.token) return;
  sw.timer = setTimeout(async () => {
    const seq = ++sw.seq, el = $("#swQuote");
    if (!el) return;
    el.innerHTML = `<span class="spin">⏳</span> quote ${esc(swVia().join(" → "))}…`;
    let r;
    try { r = await getJson(`/api/swap/quote?token=${sw.token}&pct=${sw.pct}&slippage=${sw.slip}`, null, 30000); } catch (e) { r = { ok: false, error: e.message }; }
    if (seq !== sw.seq || !$("#swQuote")) return;
    sw.last = r; sw.quotedAt=Date.now();
    if (!r.ok || !r.kyber) {
      $("#swQuote").innerHTML = `<span class="warn">${chainId() === "rh" ? "Quote belum tersedia di RH." : `${esc(swVia()[0])}: ${esc(r.error || "nggak ada rute")}`}</span><br><span class="muted">${{
        solana: "Swap tetap bisa kalau ada pool Meteora (batas max loss).", rh: "Swap tetap bisa lewat pool Uniswap v4 (batas max loss).", bnb: "Coba lagi sebentar.", ink: "Coba lagi sebentar.", xlayer: "Coba lagi sebentar." }[chainId()]
        || `Swap tetap bisa kalau ada pool Uniswap (batas ${esc(String(sw.info.maxBelowMarketPct))}% / max loss).`}</span>`;
      return;
    }
    const k = r.kyber, bad = r.belowPct != null && r.belowPct > sw.info.maxBelowMarketPct;
    $("#swQuote").innerHTML = `<div class="swbig">${fmtNum(r.amount)} ${esc(sw.tokens.find(t => t.token === sw.token)?.symbol || r.symbol || "")} ${r.inUsd ? `<span class="muted">(${mU(r.inUsd)} di harga pool)</span>` : ""}</div>
      <div class="swbig">→ <b>${fmtNum(k.out)} ${esc(r.quote)}</b> ${r.outUsd != null ? `<span class="muted">${mU(r.outUsd)}</span>` : ""}</div>
      <div>minimal diterima <b>${fmtNum(k.min)} ${esc(r.quote)}</b> (slippage ${r.slippagePct}%)${r.belowPct != null ? ` · <span class="${bad ? "neg" : r.belowPct > 5 ? "warn" : "pos"}">${r.belowPct > 0 ? r.belowPct.toFixed(1) + "% di bawah" : "di atas"} harga pool</span>` : ""}</div>
      <div class="muted">rute ${esc(swVia()[0])}: ${esc((k.dexes || []).join(", ") || "?")}${k.gasUsd ? ` · gas ≈ ${mU(k.gasUsd)}` : ""}</div>
      ${bad ? `<div class="neg">Quote ini kejauhan di bawah harga pool: KyberSwap nggak dipakai, terminal coba lewat pool Uniswap.</div>` : ""}`;
  }, debounce ? 450 : 0);
}
async function doSwap() {
  const t = sw.tokens.find(x => x.token === sw.token), r = sw.last;
  if (!sw.token || !guard()) return;
  const sym = (t && t.symbol) || (r && r.symbol) || String(sw.token || "?").slice(0, 8);
  const msg = `Swap ${sw.pct === 100 ? "SEMUA" : sw.pct + "%"} ${sym}${r && r.kyber ? ` → ≈ ${fmtNum(r.kyber.out)} ${r.quote} (minimal ${fmtNum(r.kyber.min)})` : " → " + swTo()}?\n\nSlippage ${sw.slip}%. Dikirim pakai key di .env.`;

  const b = $("#swGo");
  b.disabled = true; b.textContent = "jalan…";
  activity.kick();
  try {
    const s = await trade.call("/api/trade/swap", { token: sw.token, pct: sw.pct, slippage: sw.slip });
    if (!s.ok) throw new Error(s.error);
    toast(s.dryRun ? `🧪 swap ${sym} → ${swTo()} disimulasikan${s.note ? ": " + s.note : ""}` : `✓ ${sym} kejual → ${swTo()}${s.route ? " · " + s.route : ""}`);
    closeModal();
    if (state.wallet) loadPortfolio();
  } catch (e) { alert("Swap gagal: " + e.message); b.disabled = false; b.textContent = "Swap"; }
  activity.kick();
}

// ---------- 📊 review + journal + expectancy ----------
async function openReview(days) {
  days = days == null ? +store.get("reviewDays", 30) : days;
  store.set("reviewDays", days);
  let r;
  try { r = await getJson(`/api/review?days=${days || 0}`); } catch (e) { return alert("Review gagal: " + e.message); }
  const sign = v => v == null ? "--" : `<span class="${cls(v)}">${v > 0 ? "+" : ""}${mU(v)}</span>`;
  const ruleName = k => k.startsWith("level:") ? `entry ${k.slice(6)}` : k.startsWith("gate:") ? `gate gagal: ${k.slice(5)} (override)` :
    ({ pump1h: "flag pump 1 jam", drop6h: "flag turun 6 jam", tvl: "flag TVL tipis", pool: "flag pool muda", "vol/mcap": "flag vol/mcap", clone: "flag kloningan", hook: "flag pool ber-hook", sellers: "flag seller dominan", night: "flag entry malam" }[k] || k);
  const totalN = typeof r.chains === "number" ? r.chains : (r.n || 0);
  const exp = r.expectancy || null;
  const totalWins = r.wins != null ? r.wins : (exp ? exp.wins : 0);
  const expHtml = exp && exp.tradesN > 0 ? `
    <div class="vbox ${exp.investorATrap ? "WAIT" : exp.expectancyUsd > 0 ? "OPEN" : "CAREFUL"}" style="margin:8px 0 12px">
      <span class="lv">${esc(exp.verdict || "EXPECTANCY")}</span>
      <span>Payoff <b>${exp.payoffRatio != null ? exp.payoffRatio + "x" : "--"}</b> · Expectancy <b>${sign(exp.expectancyUsd)}/tx</b> · Profit Factor <b>${exp.profitFactor != null ? exp.profitFactor + "x" : "--"}</b> · Worst <b>${exp.worstLossPct}%</b> (butuh <b>+${exp.recoveryNeededPct}%</b> balik modal)</span>
      ${exp.investorATrap ? `<div class="neg" style="margin-top:4px">🚨 <b>INVESTOR-A TRAP:</b> Win rate tinggi (${exp.winRatePct}%) tapi tail loss memakan semua profit. Kencangkan stop-loss & kurangi size!</div>` : ""}
    </div>` : "";
  $("#modalCard").classList.add("wide");
  $("#modalCard").innerHTML = `<h3>📊 Review &amp; Expectancy <span class="muted">posisi yang udah ditutup</span></h3>
    <div class="acts">${[7, 30, 0].map(d => `<button class="btn ${d === days ? "on" : ""}" data-rdays="${d}">${d ? d + " hari" : "semua"}</button>`).join("")}
      <span class="spacer"></span><button class="btn" id="rRiskBtn">🧭 Risk Roadmap</button><a class="btn" href="/api/journal.csv" download>⬇ Jurnal CSV</a></div>
    ${ReviewSource.notes(r)}
    ${!totalN ? `<div class="empty">Belum ada posisi yang ditutup di rentang ini. Practice nggak dicatat.</div>` : `
    <div class="tnums"><span><small>posisi</small><b>${totalN}</b></span><span><small>PnL total</small><b>${sign(r.pnlUsd)}</b></span>
      <span><small>menang</small><b>${totalWins}/${totalN - (r.even || 0)}${r.winRatePct != null ? ` (${r.winRatePct}%)` : ""}${r.even ? ` · ${r.even} impas` : ""}</b></span>
      <span><small>${r.withEntry != null ? "dengan entry check" : "avg %"}</small><b>${r.withEntry != null ? r.withEntry : (r.avgPct != null ? fmtPct(r.avgPct, 2, true) : "--")}</b></span></div>
    ${expHtml}
    <h4>Per koin</h4>
    <table class="rtable"><tr><th>koin</th><th class="r">posisi</th><th class="r">PnL</th><th class="r">${r.coins && r.coins[0] && r.coins[0].feesUsd != null ? "fee" : "avg %"}</th><th class="r">menang</th></tr>
      ${(r.coins || []).map(c => `<tr><td>${c.chain ? `<span class="muted">${esc(c.chain)}</span> ` : ""}${esc(c.symbol)}</td><td class="r">${c.n}</td><td class="r">${sign(c.pnlUsd)}</td><td class="r">${c.feesUsd != null ? `<span class="pos">${mU(c.feesUsd)}</span>` : fmtPct(c.avgPct, 2, true)}</td><td class="r">${c.wins}/${c.n - (c.even || 0)}</td></tr>`).join("")}</table>
    ${ReviewSource.trades(r)}
    <h4>Aturan filter <span class="muted">rata-rata PnL posisi yang kena aturan itu vs sisanya</span></h4>
    ${(r.rules || []).length ? `<table class="rtable"><tr><th>aturan saat entry</th><th class="r">kena</th><th class="r">rata-rata</th><th class="r">sisanya</th><th>tanpa ${esc(r.bestCoin || "koin terbaik")}</th></tr>
      ${r.rules.map(x => `<tr><td>${esc(ruleName(x.rule || x.flag || ""))}</td><td class="r">${x.n != null ? x.n : x.nWith}</td><td class="r">${x.avgPnlUsd != null ? sign(x.avgPnlUsd) : fmtPct(x.avgWith, 2, true)}</td><td class="r">${x.restAvgPnlUsd != null ? sign(x.restAvgPnlUsd) : (x.avgWithout != null ? fmtPct(x.avgWithout, 2, true) : "--")}</td>
        <td>${x.holdsWithoutBest == null ? `<span class="muted">kurang data</span>` : x.holdsWithoutBest ? "tetap sama" : `<span class="warn">kebalik</span>`}</td></tr>`).join("")}</table>`
      : `<div class="muted">Belum ada posisi yang dibuka dari terminal ini dengan entry check tercatat.</div>`}`}
    <p class="muted">${esc(r.note || "")} ${r.unknown ? r.unknown + " posisi tanpa angka PnL dilewati." : ""}</p>
    <div class="acts"><span class="spacer"></span><button class="btn" id="rClose">Tutup</button></div>`;
  $("#modal").classList.remove("hidden");
  $("#rClose").onclick = closeModal;
  ReviewSource.follow(r, days, openReview);
  if ($("#rRiskBtn")) $("#rRiskBtn").onclick = () => openRiskRoadmap();
  $("#modalCard").querySelectorAll("[data-rdays]").forEach(b => b.onclick = () => openReview(+b.dataset.rdays));
}

// ---------- 🧭 risk roadmap calculator ----------
async function openRiskRoadmap() {
  const defSleeve = Math.round(Number((state.pf && state.pf.valueUsd) || 10000) || 10000);
  $("#modalCard").classList.add("wide");
  $("#modalCard").innerHTML = `<h3>🧭 Risk Roadmap <span class="muted">berapa modal per posisi biar sekali rugi nggak ngabisin saldo</span></h3>
    <div class="aform" style="display:grid;grid-template-columns:repeat(auto-fit,minmax(140px,1fr));gap:8px">
      <label>Total modal LP ($) <input id="rrSleeve" type="number" step="100" value="${defSleeve}"></label>
      <label>Tutup kalau rugi (%) <input id="rrSl" type="number" step="1" value="15"></label>
      <label>Rugi maks dari total modal (%) <input id="rrRisk" type="number" step="0.25" value="1.5"></label>
    </div>
    <div id="rrOut" style="margin:12px 0"><span class="muted">Menghitung…</span></div>
    <h4>Biar balik modal <span class="muted">untung yang dibutuhin setelah rugi</span></h4>
    <table class="rtable">
      <tr><th>Drawdown</th><th class="r">−10%</th><th class="r">−20%</th><th class="r">−30%</th><th class="r">−50%</th><th class="r">−75%</th><th class="r">−90%</th></tr>
      <tr><td>Gain balik modal</td><td class="r">+11.1%</td><td class="r">+25.0%</td><td class="r warn">+42.9%</td><td class="r warn">+100.0%</td><td class="r neg">+300.0%</td><td class="r neg">+900.0%</td></tr>
    </table>
    <p class="muted small">Modal per posisi juga dibatasi 15% dari total. Angka 1,5% dan 15% itu patokan umum manajemen risiko, bukan hasil data. Saran range ada di form buka LP, dihitung dari harga asli koinnya.</p>
    <div class="acts"><span class="spacer"></span><button class="btn" id="rrClose">Tutup</button></div>`;
  $("#modal").classList.remove("hidden");
  $("#rrClose").onclick = closeModal;
  async function calc() {
    const sleeve = parseFloat($("#rrSleeve").value) || 10000;
    const sl = parseFloat($("#rrSl").value) || 15;
    const risk = parseFloat($("#rrRisk").value) || 1.5;
    try {
      const d = await getJson(`/api/risk-roadmap?sleeve_usd=${sleeve}&stop_loss_pct=${sl}&max_risk_pct=${risk}`, null, 8000);
      if (!d || !d.ok) { $("#rrOut").innerHTML = `<span class="neg">Gagal: ${esc((d && d.error) || "?")}</span>`; return; }
      const sz = d.sizing || {};
      $("#rrOut").innerHTML = `
        <div class="tnums">
          <span><small>Modal maks per posisi</small><b class="pos">${fmtUsd(sz.recommendedPositionUsd)} (${sz.positionSleevePct}%)</b></span>
          <span><small>Rugi kalau kena batas</small><b class="neg">−${fmtUsd(sz.maxLossUsd)}</b></span>
          <span><small>Untung buat balik modal</small><b class="warn">+${sz.stopRecoveryGainPct}%</b></span>
        </div>`;
    } catch (e) {
      $("#rrOut").innerHTML = `<span class="neg">Gagal hitung: ${esc(e.message || e)}</span>`;
    }
  }
  ["#rrSleeve", "#rrSl", "#rrRisk"].forEach(s => { $(s).oninput = calc; $(s).onchange = calc; });
  calc();
}

// ---------- 🔎 narrative + rug safety + LP tape (pool detail) ----------
function narrBox(res) {
  if (!res) return `<span class="muted">Belum dicek. Klik <b>Riset &amp; cek rug</b> buat cek kontrak, holder, ticker kembar &amp; berita.</span>`;
  const validSrc = (res.sources || []).filter(x => /^https?:\/\//.test(x.url || ""));
  const linkList = arr => arr.map(x => `<a href="${esc(x.url)}" target="_blank" rel="noopener">${esc(x.title)}</a>`).join(" · ");
  const renderLinks = () => {
    if (!validSrc.length) return "";
    const grouped = validSrc.some(x => x.group);
    if (!grouped) return `<div class="narr-links muted">Buka: ${linkList(validSrc)}</div>`;
    const rows = [
      ["Resmi", validSrc.filter(x => x.group === "official")],
      ["Audit", validSrc.filter(x => x.group === "audit")],
      ["Cek X & Berita", validSrc.filter(x => x.group === "social" || x.group === "news" || !x.group)],
    ].filter(([, arr]) => arr.length);
    return `<div class="narr-links">${rows.map(([lab, arr]) => `<div class="muted"><b>${lab}:</b> ${linkList(arr)}</div>`).join("")}</div>`;
  };
  if (!res.ok) return `<span class="neg">✗ ${esc(res.error || "gagal")}</span>${renderLinks()}`;

  const risk = res.risk;
  let riskHtml = "";
  let bodyLines = String(res.text || "").split("\n");
  if (risk && risk.level) {
    const lvl = ["BAHAYA", "WASPADA", "RENDAH"].includes(risk.level) ? risk.level : "WASPADA";
    const flags = Array.isArray(risk.flags) ? risk.flags : [];
    const alerts = flags.filter(f => f.sev === "danger" || f.sev === "warn" || f.sev === "info");
    const passed = flags.filter(f => f.sev === "ok");
    const icon = sev => sev === "danger" ? "⛔" : sev === "warn" ? "⚠" : "ℹ";
    const alertHtml = alerts.length
      ? `<ul class="narr-flags">${alerts.map(f => `<li class="nf-${esc(f.sev)}"><span class="nf-ic">${icon(f.sev)}</span><span><b>${esc(f.title)}</b>${f.detail ? `<small>${esc(f.detail)}</small>` : ""}</span></li>`).join("")}</ul>`
      : "";
    const passHtml = passed.length
      ? `<details class="narr-pass"><summary>✓ ${passed.length} cek lolos</summary><ul>${passed.map(f => `<li>✓ <b>${esc(f.title)}</b>${f.detail ? ` <span class="muted">— ${esc(f.detail)}</span>` : ""}</li>`).join("")}</ul></details>`
      : "";
    riskHtml = `<div class="narr-risk ${lvl}"><span class="narr-badge">${lvl}</span><span class="narr-lbl">${esc(risk.label || "")}</span><span class="narr-aud">${risk.audited ? "Teraudit" : "Cek manual"}</span></div>${alertHtml}${passHtml}`;
    // Strip the plain-text risk header lines already shown in structured cards above
    bodyLines = bodyLines.filter(l => !l.startsWith("**Risiko rug:**") && !l.startsWith("⛔ ") && !l.startsWith("⚠ "));
  }

  const txt = esc(bodyLines.join("\n")).replace(/\*\*(.+?)\*\*/g, "<b>$1</b>").replace(/\n/g, "<br>");
  const failedSrc = Object.entries(res.sourcesStatus || {}).filter(([, st]) => st === "failed").map(([k]) => k);
  const failNote = failedSrc.length ? ` · <span class="warn">gagal: ${esc(failedSrc.join(", "))}</span>` : "";
  const cacheNote = res.cached ? " · cache (↻ buat refresh)" : "";
  return `${riskHtml}<div class="ntext">${txt}</div>${renderLinks()}<div class="muted">Dicek ${new Date(res.t * 1000).toLocaleString()}${cacheNote}${failNote}</div>`;
}
async function loadNarrative(r) {
  try {
    const d = await getJson(`/api/narrative?mint=${encodeURIComponent(r.token)}`, null, 10000);
    const el = $("#narrBox");
    if (el && state.sel === r.pool) {
      el.innerHTML = narrBox(d.result);
    }
  } catch (e) {}
}
async function runNarrative(r, force) {
  if (!trade.ready()) return alert(trade.why());
  const btn = $("#narrBtn");
  if (btn) { btn.disabled = true; btn.textContent = "🔎 mengecek…"; }
  activity.kick();
  try {
    const res = await trade.call("/api/narrative", { mint: r.token, symbol: r.symbol, pool: r.pool, force: !!force });
    if ($("#narrBox") && state.sel === r.pool) $("#narrBox").innerHTML = narrBox(res);
  } catch (e) { if ($("#narrBox")) $("#narrBox").innerHTML = `<span class="neg">✗ ${esc(e.message)}</span>`; }
  finally { if ($("#narrBtn")) { $("#narrBtn").disabled = false; $("#narrBtn").textContent = "🔎 Riset & cek rug"; } }
}
function addrUrl(addr) {
  const seg = window.__lpChain === "solana" ? "account" : "address";
  return `${EXPLORER}/${seg}/${addr || ""}`;
}
function smartBadge(sm) {
  if (!sm) return "";
  const parts = [];
  if (sm.starred) parts.push("★");
  if (sm.label) parts.push(esc(sm.label));
  else if (sm.grade && sm.grade !== "–") parts.push(`${esc(sm.grade)}${sm.score != null ? " " + Math.round(sm.score) : ""}`);
  if (!parts.length) return "";
  const tip = [
    sm.score != null ? `Skor ${sm.score}` : "",
    sm.winRate != null ? `WR ${sm.winRate}%` : "",
    sm.pnlUsd != null ? `PnL ${mU(sm.pnlUsd)}` : "",
    sm.addUsd != null ? `Add ${mU(sm.addUsd)}` : "",
    sm.nPos != null ? `${sm.nPos} pos/ev` : "",
  ].filter(Boolean).join(" · ");
  const cls = sm.starred || (sm.score != null && sm.score >= 65) ? "pos" : "muted";
  return ` <span class="badge ${cls}" title="${esc(tip)}">${parts.join(" ")}</span>`;
}
async function loadTape(r) {
  const el = $("#tapeBox");
  if (!el) return;
  el.innerHTML = `<span class="muted">Baca likuiditas masuk/keluar dari chain…</span>`;
  try {
    const d = await getJson(`/api/lptape?pool=${encodeURIComponent(r.pool)}&hours=6`, null, 120000);
    if (state.sel !== r.pool || !$("#tapeBox")) return;
    if (d.error) { $("#tapeBox").innerHTML = `<span class="neg">${esc(d.error)}</span>`; return; }
    const rows = Array.isArray(d.rows) ? d.rows : [];
    const rng = x => x.full ? "full range" : x.loPct == null ? "" : `${x.loPct >= 0 ? "+" : ""}${x.loPct.toFixed(1)}% → ${x.hiPct >= 0 ? "+" : ""}${x.hiPct.toFixed(1)}%`;
    const ago = t => { const m = Math.max(0, (Date.now() / 1000 - t) / 60); return m < 60 ? Math.round(m) + "m" : (m / 60).toFixed(1) + "j"; };
    const srcTag = d.source ? ` · <b>${esc(d.source)}</b>` : "";
    const smTag = d.smartCount ? ` · <b class="pos">🏆 ${d.smartCount} smart LP</b>` : "";
    $("#tapeBox").innerHTML = `<div class="muted">${d.hours ?? 6} jam terakhir · masuk <b class="pos">${mU(d.addUsd)}</b> · keluar <b class="neg">${mU(d.removeUsd)}</b> · ${d.wallets ?? 0} wallet${smTag}${srcTag}</div>
      ${rows.length ? `<div class="tapewrap"><table class="tape">${rows.map(x => `<tr class="${x.me ? "me" : ""}"><td class="${x.kind === "add" ? "pos" : "neg"}">${x.kind === "add" ? "+ masuk" : "− keluar"}</td>
        <td><a href="${addrUrl(x.wallet)}" target="_blank" rel="noopener">${x.me ? "lu" : short(x.wallet || "?")}</a>${smartBadge(x.smart)}</td>
        <td class="r">${x.approx ? "≈" : ""}${mU(x.usd)}</td><td class="muted">${rng(x)}</td><td class="muted r"><a href="${EXPLORER}/tx/${x.tx}" target="_blank" rel="noopener" title="${x.tx}">${x.at ? ago(x.at) : "tx"} ↗</a></td></tr>`).join("")}</table></div>`
        : `<div class="muted">Nggak ada yang nambah / narik likuiditas di window ini.</div>`}
      <div class="muted">${esc(d.note || "")}</div>`;
  } catch (e) { if ($("#tapeBox")) $("#tapeBox").innerHTML = `<span class="neg">LP tape gagal: ${esc(e.message)}</span>`; }
}

// ---------- 🏆 Smart Wallet Finder (routed RH/Elysium · built-in Solana/BNB) ----------
async function openWallets(prefillPool = "") {
  const ch = window.__lpChain || "elysium";
  $("#modalCard").classList.add("wide");
  $("#modalCard").innerHTML = `<h3>🏆 Smart Wallet Finder · ${esc(ch.toUpperCase())}</h3><div class="muted">Memuat daftar wallet…</div>`;
  $("#modal").classList.remove("hidden");
  const paint = d => {
    const rows = Array.isArray(d.rows) ? d.rows : [];
    const extBtn = d.routed && d.externalPort
      ? `<a class="btn go" href="http://${esc(location.hostname)}:${d.externalPort}" target="_blank" rel="noopener">Buka ${esc(d.source || "Wallet Finder")} (:${d.externalPort}) ↗</a>`
      : "";
    const scanBar = d.builtin ? `
      <div class="acts" style="flex-wrap:wrap;gap:6px;margin:8px 0">
        <input id="wfPoolInput" value="${esc(prefillPool || "")}" placeholder="Opsional: alamat pool spesifik (kosong = top 5 pool aktif)" style="flex:1;min-width:180px">
        <button class="btn go" id="wfScanBtn">🔍 Scan ${prefillPool ? "Pool" : "Top 5 Pools"}</button>
        <span class="muted" id="wfScanMsg"></span>
      </div>` : "";
    const tableHead = d.routed
      ? `<tr><th>WALLET</th><th class="r">SKOR</th><th class="r">POS</th><th class="r">WIN%</th><th class="r">FEE</th><th class="r">PNL</th><th></th></tr>`
      : `<tr><th></th><th>WALLET</th><th class="r">SKOR</th><th class="r">POOLS</th><th class="r">MASUK</th><th class="r">KELUAR</th><th>TOP POOLS</th><th></th></tr>`;
    const tableBody = rows.map(w => d.routed
      ? `<tr>
          <td><a href="${addrUrl(w.wallet)}" target="_blank" rel="noopener">${w.starred ? "★ " : ""}${short(w.wallet)}</a>${w.label ? ` <span class="badge pos">${esc(w.label)}</span>` : ""}</td>
          <td class="r"><b>${esc(w.grade || "–")}</b> ${w.score != null ? w.score : "–"}</td>
          <td class="r">${w.nPos ?? 0}${w.nOpen ? ` <small class="muted">(${w.nOpen} open)</small>` : ""}</td>
          <td class="r">${w.winRate != null ? w.winRate + "%" : "–"}</td>
          <td class="r">${mU(w.feeUsd)}</td>
          <td class="r ${w.pnlUsd > 0 ? "pos" : w.pnlUsd < 0 ? "neg" : ""}">${mU(w.pnlUsd)}</td>
          <td><button class="btn mini" data-wfrace="${esc(w.wallet)}">Uji di Arena</button></td>
        </tr>`
      : `<tr>
          <td><button class="btn mini" data-wfstar="${esc(w.wallet)}" data-starred="${w.starred ? "1" : "0"}" title="Star / beri label wallet ini">${w.starred ? "★" : "☆"}</button></td>
          <td><a href="${addrUrl(w.wallet)}" target="_blank" rel="noopener">${short(w.wallet)}</a>${w.label ? ` <span class="badge pos">${esc(w.label)}</span>` : ""}</td>
          <td class="r"><b>${esc(w.grade || "–")}</b> ${w.score != null ? w.score : "–"}</td>
          <td class="r">${w.poolsCount ?? 0} <small class="muted">(${w.eventsCount ?? 0} ev)</small></td>
          <td class="r pos">${mU(w.addUsd)}</td>
          <td class="r neg">${mU(w.removeUsd)}</td>
          <td class="muted">${esc((w.topPools || []).join(", ") || "–")}</td>
          <td><button class="btn mini" data-wfrace="${esc(w.wallet)}">Uji di Arena</button></td>
        </tr>`
    ).join("");
    $("#modalCard").innerHTML = `
      <div style="display:flex;align-items:center;gap:8px;flex-wrap:wrap">
        <h3 style="margin:0">🏆 Smart Wallet Finder · ${esc(ch.toUpperCase())}</h3>
        <span class="muted">${esc(d.source || "")}${d.dbAgeMin != null ? ` · update ${d.dbAgeMin}m lalu` : ""}</span>
        <span class="spacer"></span>
        ${extBtn}
        <button class="btn" id="wfClose">Tutup</button>
      </div>
      <div class="note" style="margin:6px 0">${esc(d.note || "")}</div>
      ${scanBar}
      ${rows.length ? `<div class="tapewrap" style="max-height:58vh"><table class="tape"><thead>${tableHead}</thead><tbody>${tableBody}</tbody></table></div>`
        : `<div class="empty">${d.error ? esc(d.error) : "Belum ada wallet terindeks untuk chain ini."}</div>`}`;
    $("#wfClose").onclick = closeModal;
    if ($("#wfScanBtn")) {
      $("#wfScanBtn").onclick = async () => {
        const btn = $("#wfScanBtn"), msg = $("#wfScanMsg");
        const poolVal = ($("#wfPoolInput")?.value || "").trim();
        btn.disabled = true; btn.textContent = "⏳ Scanning…";
        if (msg) msg.textContent = "Baca LP moves on-chain dari RPC…";
        try {
          const res = await getJson("/api/wallets/scan", {
            method: "POST",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify({ pool: poolVal, hours: 6, maxPools: 5 }),
          }, 180000);
          paint(res);
        } catch (e) {
          btn.disabled = false; btn.textContent = "🔍 Scan Ulang";
          if (msg) msg.textContent = "Gagal: " + (e.message || e);
        }
      };
    }
    $("#modalCard").querySelectorAll("[data-wfrace]").forEach(b => {
      b.onclick = async () => {
        b.disabled = true; b.textContent = "Baca range…";
        try {
          const s = await post("/api/paper-arena/wallet", { wallet: b.dataset.wfrace });
          if (!s.ok) throw Error(s.error || "gagal");
          closeModal(); setView("arena");
          toast(`Race ${s.symbol} mulai: range wallet itu ${s.lo}% sampai ${s.hi > 0 ? "+" : ""}${s.hi}%${s.approx ? " (perkiraan)" : ""}, lawan 5 strategi TA. Pakai uang mainan.`);
        } catch (e) { b.disabled = false; b.textContent = "Uji di Arena"; toast("✗ " + (e.message || e)); }
      };
    });
    $("#modalCard").querySelectorAll("[data-wfstar]").forEach(b => {
      b.onclick = async () => {
        const wallet = b.dataset.wfstar;
        const nextStar = b.dataset.starred !== "1";
        const lbl = nextStar ? prompt(`Label untuk wallet ${short(wallet)} (opsional):`, "") : "";
        if (nextStar && lbl === null) return;
        b.disabled = true;
        try {
          await getJson("/api/wallets/label", {
            method: "POST",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify({ wallet, starred: nextStar, label: lbl || "" }),
          });
          const refreshed = await getJson("/api/wallets?limit=40");
          paint(refreshed);
        } catch (e) { b.disabled = false; alert("Gagal simpan label: " + (e.message || e)); }
      };
    });
  };
  try {
    const d = await getJson("/api/wallets?limit=40");
    paint(d);
  } catch (e) {
    $("#modalCard").innerHTML = `<h3>🏆 Smart Wallet Finder</h3><div class="neg">Gagal memuat: ${esc(e.message || e)}</div><div class="acts"><button class="btn" onclick="closeModal()">Tutup</button></div>`;
  }
}

// ---------- settings ----------
async function openSettings() {
  let st;
  try { st = await getJson("/api/settings"); } catch (e) { alert("Gagal ambil settings: " + e.message); return; }
  const fieldHtml = f => {
    const id = "s_" + f.path.replace(/\./g, "_");
    const chg = JSON.stringify(f.value) !== JSON.stringify(f.base);
    let input;
    if (f.kind === "bool") input = `<input type="checkbox" id="${id}" ${f.value ? "checked" : ""}>`;
    else if (f.kind === "select") input = `<select id="${id}">${f.options.map(o => `<option ${o === f.value ? "selected" : ""}>${o}</option>`).join("")}</select>`;
    else input = `<input id="${id}" value="${f.value == null ? "" : f.value}" placeholder="${f.kind === "numnull" ? "off" : ""}" inputmode="decimal">`;
    return `<label class="${chg ? "chg" : ""}" title="${esc(`config.json: ${f.base == null ? "kosong" : f.base}`)}">${esc(f.label)}${chg ? " •" : ""} ${input}</label>`;
  };
  const groups = [...new Set(st.form.map(f => f.group))];
  $("#modalCard").classList.add("wide");
  $("#modalCard").innerHTML = `<h3>⚙ Settings <span class="muted">dipakai web + CLI</span></h3>
    <div class="sgrid">${groups.map(g => `<h4>${esc(g.toUpperCase())}</h4>` + st.form.filter(f => f.group === g).map(fieldHtml).join("")).join("")}</div>
    <div class="note" style="padding:8px 0 0">• = beda dari config.json (hover buat lihat nilai asal). Kosong di kolom "off" = mati / tanpa batas.</div>
    <div class="acts"><button class="btn go" id="sSave">Simpan</button><button class="btn" id="sReset">Reset ke config.json</button>
      <span class="spacer"></span><button class="btn" id="sClose">Tutup</button></div><div class="res" id="sMsg"></div>`;
  $("#modal").classList.remove("hidden");
  $("#sClose").onclick = closeModal;
  const send = async body => {
    try {
      const res = await trade.call("/api/settings", body);
      if (!res.ok) throw new Error(res.error);
      $("#sMsg").innerHTML = `<span class="pos">✓ Tersimpan.</span>`;
      try { state.cfg = await getJson("/api/config"); } catch (e) {}
      loadPools(true);
      if (state.wallet) loadPortfolio(true);
      setTimeout(closeModal, 800);
    } catch (e) { $("#sMsg").innerHTML = `<span class="neg">✗ ${esc(e.message)}</span>`; }
  };
  $("#sSave").onclick = () => {
    const changes = {};
    for (const f of st.form) {
      const el = document.getElementById("s_" + f.path.replace(/\./g, "_"));
      const v = f.kind === "bool" ? el.checked : el.value.trim();
      const cur = f.kind === "bool" || f.kind === "select" ? f.value : f.value == null ? "" : String(f.value);
      if (String(v) !== String(cur)) changes[f.path] = v;
    }
    if (!Object.keys(changes).length) return closeModal();
    send({ changes });
  };
  $("#sReset").onclick = () => { if (confirm("Balikin semua ke config.json?")) send({ reset: true }); };
}

// ---------- wiring ----------
function setUnit(u) {
  state.unit = u;
  try { localStorage.setItem("lpterm.unit." + chainId(), u); } catch (e) {}
  document.querySelectorAll("#unit button").forEach(b => b.classList.toggle("on", b.dataset.u === u));
  renderTop();
  if (state.data) renderPools();
  if (state.pf) renderPortfolio();
  const r = state.sel && findRow(state.sel);
  if (r) renderDetail(r, true);
}
function setMode(m) {
  state.mode = m;
  store.set("mode", m);
  if (state.search) { state.search = null; $("#q").value = ""; }
  paintBottom();
  document.querySelectorAll("#mode button").forEach(b => b.classList.toggle("on", b.dataset.m === m));
  if (state.data) renderPools();
}
function tightPref(name, fallback) {
  try { const v = localStorage.getItem(name); return v == null || v === "" ? fallback : v; } catch (e) { return fallback; }
}
function saveTightPref(name, value) { try { localStorage.setItem(name, value); } catch (e) {} }
let tightTimer = null;
async function loadTight() {
  const root = $("#tightRoot");
  const width = tightPref("elyterm.tightWidth", "2");
  const target = tightPref("elyterm.tightTarget", "5");
  try {
    state.tight = await getJson(`/api/tight?width=${encodeURIComponent(width)}&target=${encodeURIComponent(target)}`, null, 20000);
    const typing = document.activeElement && root.contains(document.activeElement) && /INPUT|SELECT/.test(document.activeElement.tagName);
    if (!typing) renderTight();
  } catch (e) {
    if (!state.tight) root.innerHTML = `<div class="empty">Gagal ambil tight range: ${esc(e.message)}</div>`;
  }
  clearTimeout(tightTimer);
  if (state.view === "tight") tightTimer = setTimeout(loadTight, 20000);
}
function renderTight() {
  const d = state.tight;
  if (!d) return;
  const width = d.screen.widthPct, target = d.screen.targetPctPerHour;
  const usd = tightPref("elyterm.tightUsd", String((state.data && state.data.sizeUsd) || 100));
  const rows = d.rows || [];
  $("#tightRoot").innerHTML = `
    <div class="tightwrap">
      <div class="tbox">
        <h3>Cari pool buat range sempit</h3>
        <p class="muted">${esc(d.note || "")} Sumber fee: ${esc(d.feeSource || "?")}. ${d.snapshotAgeSec == null ? "" : "Snapshot pool " + Math.round(d.snapshotAgeSec) + " dtk."}</p>
        <div class="tacts">
          <label>lebar % <input id="tw" value="${width}" style="width:64px" inputmode="decimal"></label>
          <label>target %/jam <input id="tt" value="${target}" style="width:64px" inputmode="decimal" title="Selera lo, bukan patokan aman"></label>
          <label>ukuran $ <input id="tu" value="${esc(usd)}" style="width:72px" inputmode="decimal"></label>
          <button class="btn" id="tReload">Terapkan</button>
        </div>
        <p class="muted">${d.scanned} pool di-scan dari snapshot · ${d.listed} di daftar (butuh beberapa kali lolos biar tidak kedip) · ${d.rejected} tidak lolos filter. Yang tidak lolos tetap ditampilkan dengan alasannya: lu yang mutusin. Pool mana pun (tanpa hook) juga bisa dibuka dari tombol 🎯 tight di detail pool.</p>
      </div>
      <div class="tgrid">${rows.length ? rows.map(tightCard).join("") : `<div class="empty">Belum ada pool yang lolos filter: sampel tipis, data basi, spacing terlalu kasar, atau gerak harga lebih lebar dari range. Coba lebar lebih besar atau target lebih rendah.</div>`}</div>
      ${autoBox(d)}
    </div>`;
  $("#tReload").onclick = () => {
    saveTightPref("elyterm.tightWidth", $("#tw").value);
    saveTightPref("elyterm.tightTarget", $("#tt").value);
    saveTightPref("elyterm.tightUsd", $("#tu").value);
    loadTight().then(renderTight);
  };
  $("#tightRoot").querySelectorAll("[data-plan]").forEach(b => b.onclick = () => openTightPlan(b.dataset.plan));
  $("#tGSave").onclick = () => setAutoGlobal({
    holdSec: $("#tGHold").value, cooldownSec: $("#tGCool").value, maxPerDay: $("#tGMax").value,
    maxNotionalUsd: $("#tGNot").value, slippageBps: $("#tGSlip").value,
  });
  $("#tGPause").onclick = () => setAutoGlobal({ paused: !((d.auto || {}).global || {}).paused });
}
function tightCard(c) {
  const v = c.verdict || {}, band = c.band;
  const gross = v.grossPctPerHour == null ? "--" : v.grossPctPerHour.toFixed(2) + "%/jam";
  const apr = v.simpleAprPct == null ? "--" : Math.round(v.simpleAprPct).toLocaleString("en-US") + "%";
  return `<article class="tcard ${c.listed ? "listed" : ""}">
    <h3>${esc(c.symbol || "?")} <span class="muted">${esc(c.quoteSymbol || "")} ${esc(c.dex || "")}</span> <span class="st ${v.status === "lolos filter" ? "ok" : ""}">${c.listed ? "di daftar" : esc(v.status || "")}</span></h3>
    <div class="tnums">
      <span><small>fee pool/TVL</small><b>${gross}</b></span>
      <span><small>APR sederhana</small><b>${apr}</b></span>
      <span><small>lebar di grid</small><b>${band ? band.actualWidthPct.toFixed(2) + "%" + (band.spacingCoarse ? " (grid kasar)" : "") : "--"}</b></span>
      <span><small>TVL</small><b>${fmtUsd(c.tvlUsd)}</b></span>
      <span><small>gerak 1 jam</small><b class="${band && v.movePct > band.actualWidthPct ? "warn" : ""}">${v.movePct == null ? "--" : v.movePct.toFixed(1) + "%"}</b></span>
    </div>
    <div class="muted">${esc(v.label || "")} · ${esc(v.confidence || "")}</div>
    ${(v.notes || []).concat(v.rejects || []).slice(0, 3).map(x => `<div class="muted">${esc(x)}</div>`).join("")}
    <div class="tacts">
      ${c.supported ? `<button class="btn go" data-plan="${esc(c.pool)}">Buka tight…</button>` : `<span class="muted">tidak didukung (hook / fee dinamis / spacing)</span>`}
    </div>
  </article>`;
}
function autoBox(d) {
  const a = d.auto || {}, g = a.global || {}, rules = a.rules || {};
  const names = {};
  for (const r of (state.pf && state.pf.rows) || []) names[r.id] = posName(r);
  const list = Object.entries(rules).map(([id, r]) => {
    const what = [r.tp && `TP +${r.tp}%`, r.sl && `SL ${r.sl}%`, r.trailDrop && `📈 trail ${r.trailStart ? "+" + r.trailStart + "%/" : ""}−${r.trailDrop}%`,
      r.beAt && `🛡 BE +${r.beAt}%`, r.above && r.above !== "hold" && `↑ ${ACT_WORD[r.above]}`,
      r.below && r.below !== "hold" && `↓ ${ACT_WORD[r.below]}`, r.flip && r.flip !== "off" && `🔁 flip ${r.flip}`].filter(Boolean).join(" · ");
    return `<div class="arow"><b>${esc(names[id] || r.symbol || id)}</b> <span class="muted">${esc(id)}</span> · ${esc(what)} · <span class="${r.status === "armed" ? "pos" : r.status === "done" ? "muted" : "warn"}">${esc(r.status)}</span>${r.msg ? ` <span class="muted">${esc(r.msg)}</span>` : ""}</div>`;
  }).join("") || `<div class="muted">Belum ada rule. Pasang dari dropdown TP / trailing / re-entry / flip di Portfolio, atau langsung saat buka tight.</div>`;
  const when = t => t ? new Date(t * 1000).toLocaleTimeString() : "";
  const log = (d.log || []).slice().reverse().map(x => `<div class="muted">${when(x.ts)} · ${esc(x.symbol || x.id || "")} · ${esc(x.kind || "")} ${esc(x.action || "")} ${esc(x.reason || x.error || "")}</div>`).join("") || `<div class="muted">log kosong</div>`;
  return `<div class="tbox">
    <h3>Auto ${g.paused ? "· ⏸ DIJEDA" : ""} <span class="muted">${d.practice ? "PRACTICE: cuma simulasi" : "LIVE"} · dicek tiap ${d.autoCheckSec || 60} dtk di proses server</span></h3>
    <p class="muted">Batas ini berlaku buat semua rule range (re-entry / close saat keluar range). TP, SL, trailing stop, dan breakeven langsung jalan.</p>
    <div class="aform cols">
      <label>tahan di luar range <span><input id="tGHold" value="${g.holdSec}" inputmode="numeric"> dtk</span></label>
      <label>jeda antar aksi <span><input id="tGCool" value="${g.cooldownSec}" inputmode="numeric"> dtk</span></label>
      <label>maks aksi / posisi / hari <span><input id="tGMax" value="${g.maxPerDay}" inputmode="numeric"> ×</span></label>
      <label>maks nilai posisi <span>$ <input id="tGNot" value="${g.maxNotionalUsd}" inputmode="decimal"></span></label>
      <label>slippage swap buka tight <span><input id="tGSlip" value="${g.slippageBps}" inputmode="numeric"> bps</span></label>
    </div>
    <div class="tacts"><button class="btn go" id="tGSave">Simpan batas</button><button class="btn ${g.paused ? "" : "kill"}" id="tGPause">${g.paused ? "▶ Lanjutkan semua auto" : "⏸ Jeda semua auto"}</button></div>
    <h3 style="margin-top:12px">Rule yang terpasang</h3>${list}
    <h3 style="margin-top:12px">Log</h3>${log}
  </div>`;
}
function openTightPlan(pool) {
  const g = autoGlobal();
  const card = ((state.tight && state.tight.rows) || []).find(r => r.pool === pool) || findRow(pool) || {};
  $("#modalCard").classList.remove("wide");
  $("#modalCard").innerHTML = `
    <h3>🎯 Buka tight ${esc(card.symbol || "")} <span class="muted">${esc(card.quoteSymbol || "")} ${esc(card.dex || "")}</span></h3>
    <div class="acts">
      <label>$ <input id="pUsd" value="${esc(tightPref("elyterm.tightUsd", String((state.data && state.data.sizeUsd) || 100)))}" style="width:80px" inputmode="decimal"></label>
      <label>lebar % <input id="pWidth" value="${esc(tightPref("elyterm.tightWidth", "2"))}" style="width:60px" inputmode="decimal"></label>
      <label>slippage bps <input id="pSlip" value="${g.slippageBps || 100}" style="width:60px" inputmode="numeric"></label>
    </div>
    <div id="pBody" class="muted" style="margin:10px 0">Hitung…</div>
    <p id="pWire" class="muted wire-line hidden"></p>
    <div class="aform">
      <label>Kalau harga NAIK lewat atas range <select id="pAbove"><option value="hold">diam</option><option value="reentry">re-entry (range sama, quote saja)</option><option value="close">close + swap → ${esc(swapTo(card))}</option></select></label>
      <label>Kalau harga TURUN lewat bawah range <select id="pBelow"><option value="hold">diam</option><option value="reentry">re-entry (range sama, quote saja)</option><option value="close">close + swap → ${esc(swapTo(card))}</option></select></label>
      <label>Take profit, PnL ≥ <span><input id="pTp" placeholder="off" inputmode="decimal"> %</span></label>
      <label>Stop loss, PnL ≤ −<span><input id="pSl" placeholder="off" inputmode="decimal"> %</span></label>
      <label>📈 Trailing stop (aktif +% / turun −%) <span><input id="pTrStart" placeholder="0" style="width:52px" inputmode="decimal">% / −<input id="pTrDrop" placeholder="off" style="width:52px" inputmode="decimal">%</span></label>
    </div>
    <p class="muted">Rule di atas nempel ke posisi ini begitu kebaca di portfolio (bisa diubah di sana). Di practice mode tidak ada posisi yang dibuat, jadi rule tidak dipasang.</p>
    <div class="acts"><button class="btn go" id="pGo" ${trade.ready() ? "" : "disabled"} title="${esc(trade.why())}">${trade.ready() ? (practice() ? "🧪 Simulasi" : "⚡ Buka tight") : "🔒 " + esc(trade.why())}</button><span class="spacer"></span><button class="btn" id="pClose">Tutup</button></div>
    <div class="res" id="pMsg"></div>`;
  $("#modal").classList.remove("hidden");
  wireLine("#pWire");
  $("#pAbove").value = tightPref("elyterm.tightAbove", "hold");
  $("#pBelow").value = tightPref("elyterm.tightBelow", "hold");
  $("#pClose").onclick = closeModal;
  let rev = null, timer = null, seq = 0;
  const vals = () => ({ usd: parseFloat($("#pUsd").value) || 0, widthPct: parseFloat($("#pWidth").value) || 0, slippageBps: parseInt($("#pSlip").value, 10) || 100 });
  async function plan() {
    const my = ++seq, v = vals();
    if (!(v.usd > 0) || !(v.widthPct > 0)) { $("#pBody").innerHTML = `<span class="neg">Isi ukuran dan lebar.</span>`; rev = null; return; }
    let r;
    try { r = await post("/api/tight/plan", Object.assign({ pool }, v)); } catch (e) { r = { ok: false, error: e.message }; }
    if (my !== seq || !$("#pBody")) return;
    if (!r.ok) { rev = null; $("#pBody").innerHTML = `<span class="neg">${esc(r.error || "plan gagal")}</span>`; return; }
    rev = r;
    const band = r.band, net = r.net || {}, sizePct = r.tvlUsd ? v.usd / r.tvlUsd * 100 : null;
    $("#pBody").innerHTML = `<div class="tnums">
        <span><small>range di grid pool</small><b>${band.actualWidthPct.toFixed(2)}%${band.spacingCoarse ? " (grid lebih kasar dari yang diminta)" : ""}</b></span>
        <span><small>tick</small><b>${band.tickLower} → ${band.tickUpper}</b></span>
        <span><small>di-swap dulu</small><b>${r.swapFrac != null ? (r.swapFrac * 100).toFixed(0) + "% ≈ " + fmtUsd(v.usd * r.swapFrac) : "--"}</b></span>
        <span><small>ukuran vs TVL</small><b class="${sizePct > 25 ? "warn" : ""}">${sizePct == null ? "--" : sizePct.toFixed(1) + "%"}</b></span>
      </div>
      <div>${(r.steps || []).map(s => `<span title="${esc(s.note)}">${s.n}. <b>${esc(s.what)}</b> ${s.usd != null ? fmtUsd(s.usd) : ""}</span>`).join(" → ")}</div>
      <div class="muted" style="margin-top:6px">${esc(r.flowNote || "")}</div>
      <div class="muted">${net.known ? `Proxy fee 1 jam ${fmtUsd(net.grossUsd)} − fee swap ${fmtUsd(net.swapCostUsd)}. ${esc(r.costNote || "")}` : esc(net.note || "")}</div>`;
  }
  ["#pUsd", "#pWidth", "#pSlip"].forEach(s => { $(s).oninput = () => { clearTimeout(timer); timer = setTimeout(plan, 300); }; });
  plan();
  $("#pGo").onclick = async () => {
    if (!trade.ready() || !rev) return;
    const v = vals();
    const rule = {
      above: $("#pAbove").value, below: $("#pBelow").value,
      tp: $("#pTp").value.trim(), sl: $("#pSl").value.trim(),
      trailStart: $("#pTrStart").value.trim(), trailDrop: $("#pTrDrop").value.trim(),
    };
    saveTightPref("elyterm.tightUsd", String(v.usd));
    saveTightPref("elyterm.tightAbove", rule.above);
    saveTightPref("elyterm.tightBelow", rule.below);
    const btn = $("#pGo");
    btn.disabled = true;
    activity.kick();
    $("#pMsg").textContent = practice() ? "Simulasi di chain…" : "Swap + mint… (±10–60 detik, jangan ditutup)";
    try {
      const s = await trade.call("/api/trade/tight-open", Object.assign({ pool, symbol: card.symbol, rule }, v));
      if (!$("#pMsg")) return;
      setTimeout(() => { const m = $("#pMsg"); if (m) m.scrollIntoView({ block: "nearest" }); }, 0);
      $("#pMsg").innerHTML = s.ok
        ? `${stepsHtml(s)}<br>${s.dryRun ? "✓ Simulasi lolos." : `✓ Tight kebuka${(s.positions || []).length ? ": NFT #" + s.positions.join(", #") : ""}.${ruleSaid(s)}`}${practiceNote(s)}`
        : `<span class="neg">✗ ${esc(s.stage || "")} ${esc(s.error || "gagal")}${s.sent ? "<br>Sebagian transaksi sudah terkirim (token ada di wallet). Cleanup bisa jual balik." : ""}</span>`;
      if (s.ok && !s.dryRun) { loadPortfolio(true); setTimeout(() => loadPortfolio(true), 6000); }
    } catch (e) { if ($("#pMsg")) $("#pMsg").innerHTML = `<span class="neg">✗ ${esc(e.message || e)}</span>`; }
    finally { btn.disabled = !trade.ready(); }
  };
}
document.addEventListener("click", e => { const b = e.target.closest("[data-tightopen]"); if (b) openTightPlan(b.dataset.tightopen); });
function setView(v) {
  if (v === "pro" && chainId() !== "solana") v = "pools";      // DLMM Pro only exists inside Solana
  if (v === "home" && !narrow()) v = "portfolio";              // "Posisi lo" is the phone's first screen
  state.view = v;
  document.querySelectorAll(".tab").forEach(b => b.classList.toggle("on", b.dataset.view === v));
  $("#viewPools").classList.toggle("hidden", v !== "pools");
  $("#viewPortfolio").classList.toggle("hidden", v !== "portfolio");
  $("#viewTight").classList.toggle("hidden", v !== "tight");
  $("#viewArena")?.classList.toggle("hidden", v !== "arena");
  $("#viewPro")?.classList.toggle("hidden", v !== "pro");
  document.body.classList.toggle("prov", v === "pro");
  document.body.classList.toggle("pf", v === "portfolio");
  document.body.classList.toggle("tight", v === "tight" || v === "arena" || v === "pro" || v === "notes");
  $("#viewHome")?.classList.toggle("hidden", v !== "home");
  $("#viewNotes")?.classList.toggle("hidden", v !== "notes");
  document.body.dataset.view = v;
  if (!narrow()) store.set("view", v);                          // shared with the Mac: the phone always starts on its positions
  paintBottom();
  if (v === "portfolio" && !state.pf && $("#wallet").value.trim()) loadPortfolio();
  if (v === "tight") loadTight();
  window.PaperArena?.show(v === "arena");
  window.DlmmPro?.show(v === "pro");
  window.Phone?.show(v);
}
function paintBottom() {
  const tab = { portfolio: "home", tight: "pools", pro: "pools" }[state.view] || state.view;
  document.querySelectorAll("#bottomnav button").forEach(b => b.classList.toggle("on", b.dataset.view === tab));
  document.querySelectorAll("#poolTabs button").forEach(b => b.classList.toggle("on",
    b.dataset.view === state.view && (!b.dataset.m || b.dataset.m === state.mode)));
}
function paintBell() {
  const b = $("#bellBtn");
  b.textContent = state.notify ? "🔔" : "🔕";
  b.title = state.notify ? "Notifikasi nyala (PING baru, exit alert). Klik buat matiin." : "Nyalain notifikasi browser: PING baru + exit alert";
}
const closeModal = () => { $("#modal").classList.add("hidden"); $("#modalCard").classList.remove("wide"); };

document.querySelectorAll(".tab").forEach(b => b.onclick = () => setView(b.dataset.view));
document.querySelectorAll("#win button").forEach(b => b.onclick = () => {
  state.win = b.dataset.w;
  document.querySelectorAll("#win button").forEach(x => x.classList.toggle("on", x === b));
  store.set("win", state.win);
  if (state.data) renderPools();
});
document.querySelectorAll("#pools th[data-sort]").forEach(th => th.onclick = () => {
  const k = th.dataset.sort;
  state.sort = { key: k, desc: state.sort.key === k ? !state.sort.desc : k !== "symbol" };
  store.set("sort", state.sort);
  renderPools();
});
document.querySelectorAll("#mode button").forEach(b => b.onclick = () => setMode(b.dataset.m));
document.querySelectorAll("#unit button").forEach(b => b.onclick = () => setUnit(b.dataset.u));
$("#setBtn").onclick = openSettings;
$("#idxChip").onclick = () => loadPools(true);
$("#stAge").onclick = () => loadPools(true);
$("#bellBtn").onclick = async () => {
  if (!state.notify && "Notification" in window && Notification.permission !== "granted") {
    const p = await Notification.requestPermission().catch(() => "denied");
    if (p !== "granted") { alert("Browser nolak notifikasi. Izinin di setting browser buat localhost."); return; }
  }
  state.notify = !state.notify;
  store.set("notify", state.notify);
  paintBell();
};
document.addEventListener("click", e => {
  const st = e.target.closest("[data-star]");
  if (!st) return;
  e.stopPropagation();
  const r = findRow(st.dataset.star);
  toggleWatch(st.dataset.star, r ? r.symbol : "");
}, true);
$("#q").addEventListener("input", () => { if (state.search && !$("#q").value.trim()) { state.search = null; } if (state.data) renderPools(); });
$("#q").addEventListener("keydown", e => { if (e.key === "Enter") runSearch($("#q").value.trim()); });
["#hideSkip", "#tvl", "#quote", "#dex"].forEach(s => $(s).addEventListener("change", () => {
  store.set("filters", { skip: $("#hideSkip").checked, quote: $("#quote").value });
  store.set("tvl", $("#tvl").value);
  try { localStorage.setItem("elyterm.dex", $("#dex").value); } catch (e) {}
  if (state.data) renderPools();
}));
function applyCols() {
  let cols = null;
  try { cols = JSON.parse(localStorage.getItem("elyterm.cols") || "null"); } catch (e) {}
  document.querySelectorAll("#cols input").forEach(el => {
    const on = !cols || cols[el.dataset.col] !== false;
    el.checked = on;
    document.body.classList.toggle("hide-" + el.dataset.col, !on);
  });
}
$("#cols").addEventListener("change", () => {
  const cols = {};
  document.querySelectorAll("#cols input").forEach(el => { cols[el.dataset.col] = el.checked; });
  try { localStorage.setItem("elyterm.cols", JSON.stringify(cols)); } catch (e) {}
  applyCols();
});
const onPoolClick = e => {
  const tr = e.target.closest("tr, .pcard");
  if (!tr || !state.data) return;
  const r = findRow(tr.dataset.pool);
  if (!r) return;
  const z = e.target.closest("[data-zap]");
  if (z) {
    if (z.dataset.zap === "ask") return openZap(r, state.data.sizeUsd);
    return quickZap(r, parseFloat(z.dataset.zap));
  }
  renderDetail(r);
};
$("#pools tbody").addEventListener("click", onPoolClick);
$("#poolCards").addEventListener("click", onPoolClick);
$("#detail").addEventListener("click", async e => {
  if (e.target.closest("[data-closesheet]")) { document.body.classList.remove("sheet"); return; }
  const z = e.target.closest("[data-zap]"), r = state.sel && findRow(state.sel);
  if (z && r) return z.dataset.zap === "ask" ? openZap(r, state.data.sizeUsd) : quickZap(r, parseFloat(z.dataset.zap));
  const c = e.target.closest("[data-copy]");
  if (c) { try { await navigator.clipboard.writeText(c.dataset.copy); c.textContent = "copied ✓"; } catch (err) {} }
});
$("#modal").addEventListener("click", e => { if (e.target.id === "modal") closeModal(); });
document.addEventListener("keydown", e => {
  if (e.key === "Escape") return closeModal();
  if (/INPUT|SELECT|TEXTAREA/.test((e.target && e.target.tagName) || "")) return;
  if (e.key === "/") { e.preventDefault(); setView("pools"); $("#q").focus(); }
  else if (e.key === "u") setUnit(state.unit === "usd" ? "eth" : "usd");
  else if (e.key >= "1" && e.key <= "4") setMode(["all", "pass", "ping", "watch"][+e.key - 1]);
});
$("#keyBtn").onclick = async () => {
  try { state.cfg = await getJson("/api/config"); trade.info = state.cfg && state.cfg.trade; paintWallet(); } catch (e) {}
  if (trade.ready()) {
    $("#wallet").value = trade.info.wallet;
    return alert(`Trading wallet: ${trade.info.wallet}${trade.info.pin ? "\nPIN aktif (ELYSIUM_WEB_PIN)." : "\nTrading cuma dari Mac ini."}${practice() ? "\n\nPRACTICE MODE nyala: semua tombol cuma simulasi." : ""}`);
  }
  const chk = (trade.info && trade.info.envCheck) || [];
  alert(trade.why() + (chk.length ? "\n\nCek:\n• " + chk.join("\n• ") : "")
    + "\n\nDi elysium_terminal/.env (satu baris, tanpa spasi, tanpa kutip):\nELYSIUM_PRIVATE_KEY=<64 hex>\n\nKey Robinhood (RH_PRIVATE_KEY) nggak dipakai di sini.\nSave, lalu klik chip ini lagi. Di Terminal: python3 -m elysium_terminal doctor");
};
const onPfClick = e => {
  const b = e.target.closest("[data-act]");
  if (!b || !state.pf) return;
  const p = rowOf(b.dataset.id);
  if (!p) return;
  const a = b.dataset.act;
  if (a === "close") return closePos(p);
  if (a === "claim") return claimPos(p);
  if (a === "swap") return swapPos(p);
  if (a === "reenter") return reenterPos(p);
  if (a === "flip") return flipPos(p);
  if (a === "auto") return openAuto(p);
  if (a === "depth") return toggleDepth(p.id);
  if (a === "resume") return resumeAuto(p.id);
};
$("#positions tbody").addEventListener("click", onPfClick);
$("#pfCards").addEventListener("click", onPfClick);
$("#cleanupBtn").onclick = () => cleanupWallet($("#cleanupBtn"));
$("#swapBtn").onclick = () => openSwap();
$("#swapBtn2").onclick = () => openSwap();
$("#cleanupBtn2").onclick = () => cleanupWallet($("#cleanupBtn2"));
$("#reviewBtn").onclick = () => openReview();
$("#reviewBtn2").onclick = () => openReview();
if ($("#riskBtn")) $("#riskBtn").onclick = () => openRiskRoadmap();
if ($("#riskBtn2")) $("#riskBtn2").onclick = () => openRiskRoadmap();
if ($("#walletsBtn")) $("#walletsBtn").onclick = () => openWallets();
if ($("#walletsBtn2")) $("#walletsBtn2").onclick = () => openWallets();
$("#loadWallet").onclick = () => loadPortfolio(true);
$("#wallet").addEventListener("keydown", e => { if (e.key === "Enter") loadPortfolio(true); });
document.querySelectorAll("#bottomnav button, #poolTabs button").forEach(b => b.onclick = () => {
  document.body.classList.remove("sheet");
  setView(b.dataset.view);
  if (b.dataset.m) setMode(b.dataset.m);
  scrollTo(0, 0);
});

(async function init() {
  window.__elyStarted = true;
  activity.load();
  await store.pull();
  state.win = store.get("win", "1h");
  document.querySelectorAll("#win button").forEach(x => x.classList.toggle("on", x.dataset.w === state.win));
  state.sort = store.get("sort", state.sort);
  try {
    if (!chainMeta().hasDexFilter) $("#dex").value = "";
    else if (localStorage.getItem("elyterm.dex") != null) $("#dex").value = localStorage.getItem("elyterm.dex");
  } catch (e) {}
  applyCols();
  const f = store.get("filters", null);
  if (f) { $("#hideSkip").checked = f.skip !== false; $("#quote").value = f.quote || ""; }
  $("#tvl").value = store.get("tvl", "2000");
  let savedUnit = null;
  try { savedUnit = localStorage.getItem("lpterm.unit." + chainId()); } catch (e) {}
  state.unit = (savedUnit === "usd" || savedUnit === "eth") ? savedUnit : (chainMeta().defaultUnit || "usd");
  document.querySelectorAll("#unit button").forEach(b => b.classList.toggle("on", b.dataset.u === state.unit));
  state.mode = store.get("mode", "all");
  document.querySelectorAll("#mode button").forEach(b => b.classList.toggle("on", b.dataset.m === state.mode));
  state.notify = store.get("notify", false) && "Notification" in window && Notification.permission === "granted";
  paintBell();
  state.watch = store.get("watch", []);
  $("#poolsEmpty").classList.remove("hidden");
  const pools = loadPools();
  try { state.cfg = await getJson("/api/config"); } catch (e) {}
  trade.info = state.cfg && state.cfg.trade;
  initDesk();
  const ver = state.cfg && state.cfg.version;
  if (ver) $("#ver").textContent = ver;
  if (state.cfg?.updateNote) {
    $("#updateNote").textContent = `⚠ ${state.cfg.updateNote}`;
    $("#updateNote").classList.remove("hidden");
  }
  paintWallet();
  $("#wallet").value = (trade.info && trade.info.wallet) || store.get("wallet", "") || (state.cfg && state.cfg.wallet) || "";
  try { setView(narrow() ? "home" : store.get("view", "pools")); } catch (e) { setView("pools"); }
  window.PoolAlerts?.start();
  await pools;
  loadWatch();
  if ($("#wallet").value.trim()) loadPortfolio().then(() => window.Phone?.resume());
  const every = Math.max(1, +((state.cfg && state.cfg.cfg && state.cfg.cfg.web && state.cfg.cfg.web.refreshMin) || 2)) * 60000;
  const beat = () => { if (!document.hidden) fetch("/api/heartbeat").catch(() => {}); };
  beat();
  setInterval(beat, 20000);
  setInterval(() => { if (!document.hidden) loadPools(); }, every);
  // portfolio: every 30 s while you look at it (the server caches 25 s), every few minutes otherwise
  let pfTick = 0;
  setInterval(() => {
    if (document.hidden || !state.wallet || Object.keys(state.busy).length) return;
    pfTick++;
    if (state.view === "portfolio" || pfTick % 6 === 0) loadPortfolio();
  }, 30000);
  document.addEventListener("visibilitychange", () => { if (!document.hidden) { activity.load(); loadPools(); if (state.wallet) loadPortfolio(); } });
  setInterval(tickAge, 5000);
})();

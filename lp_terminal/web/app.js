/* LP Terminal — Unified Multi-Chain Frontend (Elysium · RH · Solana DLMM) */
const $ = s => document.querySelector(s);
const esc = s => String(s ?? "").replace(/[&<>"']/g, c => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
const fmtUsd = n => n == null || !isFinite(n) ? "--" : n >= 1e6 ? "$" + (n / 1e6).toFixed(2) + "M" : n >= 1e3 ? "$" + (n / 1e3).toFixed(1) + "k" : "$" + Number(n).toFixed(2);
const fmtPct = (n, d = 1, sign = false) => n == null || !isFinite(n) ? "--" : (sign && n > 0 ? "+" : "") + Number(n).toFixed(d) + "%";
const fmtNum = n => n == null || !isFinite(n) ? "--" : Number(n) >= 1000 ? Number(n).toLocaleString("en-US", { maximumFractionDigits: 2 }) : Number(n).toPrecision(5);
const cls = n => n == null ? "" : n > 0 ? "pos" : n < 0 ? "neg" : "";

const store = {
  get: (k, d) => { try { const v = localStorage.getItem("lpterm." + k); return v ? JSON.parse(v) : d; } catch { return d; } },
  set: (k, v) => { try { localStorage.setItem("lpterm." + k, JSON.stringify(v)); } catch {} },
};

const state = {
  cfg: null,
  chain: store.get("chain", "elysium"),
  view: store.get("view", "pools"),
  mode: store.get("mode", "all"),
  win: store.get("win", "1h"),
  sort: store.get("sort", { key: "fees", desc: true }),
  pools: null,
  pf: null,
  tight: null,
  watch: new Set(),
  sel: null,
  actOpen: store.get("actOpen", true),
};

async function getJson(url, timeout = 25000) {
  const c = new AbortController();
  const t = setTimeout(() => c.abort(), timeout);
  try {
    const r = await fetch(url, { signal: c.signal });
    const j = await r.json();
    if (!r.ok && !j.error) throw new Error("HTTP " + r.status);
    return j;
  } finally { clearTimeout(t); }
}

async function postJson(url, body) {
  const r = await fetch(url, {
    method: "POST",
    headers: { "Content-Type": "application/json", "X-LP-Trade": "1" },
    body: JSON.stringify(body || {}),
  });
  return r.json();
}

let toastTimer = null;
function toast(msg) {
  const el = $("#toast");
  el.textContent = msg;
  el.classList.remove("hidden");
  clearTimeout(toastTimer);
  toastTimer = setTimeout(() => el.classList.add("hidden"), 3200);
}

function closeModal() {
  $("#modal").classList.add("hidden");
  $("#modalCard").classList.remove("wide");
}
$("#modal").addEventListener("click", e => { if (e.target === $("#modal")) closeModal(); });

// ---- Chain & View switching ----
function setChain(c) {
  state.chain = c;
  store.set("chain", c);
  document.querySelectorAll("#chainBar button").forEach(b => b.classList.toggle("on", b.dataset.c === c));
  const tightOk = c === "elysium" || c === "rh";
  $("#tabTight").classList.toggle("hidden", !tightOk);
  if (!tightOk && state.view === "tight") setView("pools");
  loadPools();
  loadPortfolio();
  if (state.view === "tight") loadTight();
}

function setView(v) {
  state.view = v;
  store.set("view", v);
  document.querySelectorAll(".tab").forEach(b => b.classList.toggle("on", b.dataset.view === v));
  document.querySelectorAll("#bottomNav button[data-view]").forEach(b => b.classList.toggle("on", b.dataset.view === v));
  $("#viewPools").classList.toggle("hidden", v !== "pools");
  $("#viewTight").classList.toggle("hidden", v !== "tight");
  $("#viewPortfolio").classList.toggle("hidden", v !== "portfolio");
  document.body.classList.toggle("full", v !== "pools");
  if (v === "tight") loadTight();
  if (v === "portfolio") loadPortfolio();
}

function setMode(m) {
  state.mode = m;
  store.set("mode", m);
  document.querySelectorAll("#modeBar button").forEach(b => b.classList.toggle("on", b.dataset.m === m));
  renderPools();
}

// ---- Pools ----
async function loadPools(force = false) {
  $("#poolsEmpty").textContent = "Memuat pool…";
  $("#poolsEmpty").classList.remove("hidden");
  try {
    state.pools = await getJson(`/api/pools?chain=${encodeURIComponent(state.chain)}&force=${force ? 1 : 0}`, 35000);
    renderPools();
  } catch (e) {
    $("#poolsEmpty").textContent = "Gagal memuat pool: " + e.message;
  }
}

function renderPools() {
  const d = state.pools;
  if (!d) return;
  const q = ($("#q").value || "").trim().toLowerCase();
  const minTvl = +($("#tvlFilter").value || 0);
  const hideSkip = $("#hideSkip").checked;
  const w = state.win;
  document.querySelectorAll(".wl").forEach(el => el.textContent = w);

  let rows = (d.rows || []).slice();
  const pingSet = new Set((d.ping || []).map(x => `${x.chain || d.chain}:${x.pool}`));
  $("#nPing").textContent = (d.ping || []).length || "";
  $("#nWatch").textContent = state.watch.size || "";

  rows = rows.filter(r => {
    const key = `${r.chain}:${r.pool}`;
    if (state.mode === "pass" && !["OPEN", "CAREFUL"].includes((r.verdict || {}).level)) return false;
    if (state.mode === "ping" && !pingSet.has(key) && !r.pingRank) return false;
    if (state.mode === "watch" && !state.watch.has(key)) return false;
    if (hideSkip && (r.verdict || {}).level === "SKIP") return false;
    if (minTvl && (r.tvlUsd || 0) < minTvl) return false;
    if (q && !`${r.symbol} ${r.quoteSymbol} ${r.token} ${r.pool} ${r.chain}`.toLowerCase().includes(q)) return false;
    return true;
  });

  const val = r => {
    const k = state.sort.key;
    if (k === "symbol") return r.symbol || "";
    if (k === "fees") return (r.feePctDay || {})[w] ?? -1;
    if (k === "chg1h") return (r.chg || {})["1h"] ?? -999;
    if (k === "score") return (r.verdict || {}).score ?? -999;
    return r[k] ?? -1;
  };
  rows.sort((a, b) => {
    const va = val(a), vb = val(b);
    const cmp = typeof va === "string" ? va.localeCompare(vb) : (va - vb);
    return state.sort.desc ? -cmp : cmp;
  });

  $("#poolCount").textContent = `${rows.length} pool`;
  $("#poolsEmpty").classList.toggle("hidden", rows.length > 0);
  if (!rows.length) $("#poolsEmpty").textContent = "Tidak ada pool yang cocok dengan filter.";

  $("#poolsBody").innerHTML = rows.map(r => {
    const v = r.verdict || { level: "WAIT", reasons: [] };
    const wkey = `${r.chain}:${r.pool}`;
    const watched = state.watch.has(wkey);
    const fday = (r.feePctDay || {})[w];
    const fUsd = (r.fees || {})[w];
    const c1 = (r.chg || {})["1h"], c24 = (r.chg || {})["24h"];
    const sel = state.sel && state.sel.pool === r.pool && state.sel.chain === r.chain;
    return `<tr class="${sel ? "sel" : ""}" data-pool="${esc(r.pool)}" data-chain="${esc(r.chain)}">
      <td>
        <div class="symcell">
          <button class="star ${watched ? "on" : ""}" data-star="${esc(wkey)}">${watched ? "★" : "☆"}</button>
          <span class="ctag ${esc(r.chain)}">${esc(r.chain === "solana" ? "SOL" : r.chain === "elysium" ? "ELY" : "RH")}</span>
          <b>${esc(r.symbol)}/${esc(r.quoteSymbol)}</b>
          ${r.pingRank ? `<span class="badge OPEN">📡#${r.pingRank}</span>` : ""}
        </div>
        <div class="sub">${esc(r.dex || "")} · fee ${r.lpFeePct ?? "?"}%${r.ageHours != null ? ` · ${r.ageHours < 24 ? r.ageHours.toFixed(1) + "j" : (r.ageHours / 24).toFixed(0) + "h"}` : ""}</div>
      </td>
      <td class="r"><b>${fmtUsd(r.tvlUsd)}</b><div class="sub">vol ${fmtUsd((r.vol || {})[w])}</div></td>
      <td class="r"><b class="pos">${fmtPct(fday, 1)}</b><div class="sub">${fmtUsd(fUsd)}</div></td>
      <td class="r"><b class="${cls(c1)}">${fmtPct(c1, 1, true)}</b><div class="sub ${cls(c24)}">${fmtPct(c24, 0, true)}</div></td>
      <td class="r"><b>${fmtUsd(r.mcapUsd)}</b><div class="sub">${r.volMcap24h != null ? r.volMcap24h + "x" : "--"}</div></td>
      <td><span class="badge ${esc(v.level)}">${esc(v.level)}</span><div class="sub">${esc(((v.reasons || [])[0] || {}).text || "")}</div></td>
      <td><button class="btn go mini" data-zap="${esc(r.pool)}" data-chain="${esc(r.chain)}">⚡ Zap</button></td>
    </tr>`;
  }).join("");
}

function renderDetail(r) {
  state.sel = r;
  const v = r.verdict || { level: "WAIT", reasons: [], info: [] };
  const chMeta = (state.cfg && state.cfg.chains && state.cfg.chains[r.chain]) || {};
  const tightBtn = chMeta.capabilities && chMeta.capabilities.tight ? `<button class="btn" id="dTightBtn">🎯 Tight</button>` : "";
  $("#detailPane").innerHTML = `
    <div class="dhead">
      <span class="ctag ${esc(r.chain)}">${esc(chMeta.short || r.chain)}</span>
      <h3>${esc(r.symbol)} / ${esc(r.quoteSymbol)}</h3>
      <span class="spacer"></span>
      <span class="badge ${esc(v.level)}">${esc(v.level)}</span>
    </div>
    <div class="muted" style="font-size:11.5px">${esc(r.dex || "")} · fee ${r.lpFeePct ?? "?"}% ${r.url ? `· <a href="${esc(r.url)}" target="_blank" style="color:var(--accent)">Buka Chart ↗</a>` : ""}</div>
    <div class="dgrid">
      <div class="dstat"><small>TVL</small><b>${fmtUsd(r.tvlUsd)}</b></div>
      <div class="dstat"><small>Fee 1h / hari</small><b class="pos">${fmtPct((r.feePctDay || {})["1h"], 1)}</b></div>
      <div class="dstat"><small>Volume 24h</small><b>${fmtUsd((r.vol || {})["24h"])}</b></div>
      <div class="dstat"><small>Mcap</small><b>${fmtUsd(r.mcapUsd)}</b></div>
    </div>
    <div class="zaprow">
      <button class="btn go" id="dZapHalf">⚡ $${Math.round((chMeta.sizeUsd || 400) / 2)}</button>
      <button class="btn go" id="dZapFull">⚡ $${Math.round(chMeta.sizeUsd || 400)}</button>
      ${tightBtn}
      <button class="btn" id="dSwapBtn">🔁 Swap → USDC</button>
    </div>
    <div class="dsec">
      <h4>Entry Check</h4>
      ${(v.reasons || []).map(x => `<div class="reason ${x.ok ? "pos" : x.flag ? "warn" : "neg"}">${x.ok ? "✓" : x.flag ? "⚠" : "✗"} ${esc(x.text)}</div>`).join("")}
      ${(v.info || []).map(x => `<div class="reason muted">• ${esc(x.text)}</div>`).join("")}
    </div>
    <div class="dsec">
      <h4>🔎 Riset Narasi (Claude Code)</h4>
      <button class="btn mini" id="dNarrBtn">Jalankan Riset</button>
      <div id="dNarrOut" class="sub" style="margin-top:6px;white-space:pre-wrap"></div>
    </div>`;
  $("#dZapHalf").onclick = () => runTrade(r.chain, "open", { pool: r.pool, symbol: r.symbol, usd: Math.round((chMeta.sizeUsd || 400) / 2) });
  $("#dZapFull").onclick = () => runTrade(r.chain, "open", { pool: r.pool, symbol: r.symbol, usd: Math.round(chMeta.sizeUsd || 400) });
  if ($("#dTightBtn")) $("#dTightBtn").onclick = () => openTightModal(r);
  $("#dSwapBtn").onclick = () => openSwap(r.chain, r.token);
  $("#dNarrBtn").onclick = async () => {
    $("#dNarrOut").textContent = "Meriset narasi via Claude Code…";
    const res = await postJson("/api/narrative", { chain: r.chain, token: r.token, symbol: r.symbol });
    $("#dNarrOut").textContent = res.ok ? res.text : "Gagal: " + (res.error || "?");
  };
  getJson(`/api/narrative?chain=${encodeURIComponent(r.chain)}&token=${encodeURIComponent(r.token)}`).then(n => {
    if (n && n.result && n.result.text && $("#dNarrOut")) $("#dNarrOut").textContent = n.result.text;
  }).catch(() => {});
}

// ---- Tight Range ----
async function loadTight() {
  if (state.chain !== "elysium" && state.chain !== "rh") {
    $("#tightRoot").innerHTML = `<div class="empty">Pilih chain <b>Elysium</b> atau <b>RH</b> di header untuk Tight Range.</div>`;
    return;
  }
  const w = $("#tWidth").value || 2, t = $("#tTarget").value || 5;
  $("#tightRoot").innerHTML = `<div class="empty">Memuat Tight Range ${esc(state.chain)}…</div>`;
  try {
    const d = state.tight = await getJson(`/api/tight?chain=${encodeURIComponent(state.chain)}&width=${encodeURIComponent(w)}&target=${encodeURIComponent(t)}`);
    const rows = d.rows || [];
    if (!rows.length) { $("#tightRoot").innerHTML = `<div class="empty">Belum ada pool yang cocok.</div>`; return; }
    $("#tightRoot").innerHTML = rows.map(c => `
      <article class="tcard ${c.listed ? "listed" : ""}">
        <h3><span class="ctag ${esc(c.chain)}">${esc(c.chain === "elysium" ? "ELY" : "RH")}</span> ${esc(c.symbol)}/${esc(c.quoteSymbol)} <span class="spacer"></span><span class="badge ${c.listed ? "OPEN" : "WAIT"}">${c.listed ? "LOLOS" : "WATCH"}</span></h3>
        <div class="tnums">
          <span><small>Fee/TVL</small><b class="pos">${c.verdict.grossPctPerHour}%/jam</b></span>
          <span><small>TVL</small><b>${fmtUsd(c.tvlUsd)}</b></span>
          <span><small>Gerak 1h</small><b>${c.verdict.movePct.toFixed(1)}%</b></span>
        </div>
        <button class="btn go" data-topen="${esc(c.pool)}">🎯 Buka Tight…</button>
      </article>`).join("");
    $("#tightRoot").querySelectorAll("[data-topen]").forEach(b => b.onclick = () => {
      const card = rows.find(x => x.pool === b.dataset.topen);
      if (card) openTightModal(card);
    });
  } catch (e) {
    $("#tightRoot").innerHTML = `<div class="empty neg">Gagal: ${esc(e.message)}</div>`;
  }
}

function openTightModal(r) {
  const usd = $("#tUsd").value || 200, w = $("#tWidth").value || 2;
  $("#modalCard").innerHTML = `
    <h3>🎯 Buka Tight · ${esc(r.symbol)} (${esc(r.chain)})</h3>
    <div class="aform">
      <label>Ukuran ($) <input id="tmUsd" value="${esc(usd)}" inputmode="decimal"></label>
      <label>Lebar range (%) <input id="tmW" value="${esc(w)}" inputmode="decimal"></label>
      <label>Auto TP (%) <input id="tmTp" placeholder="off" inputmode="decimal"></label>
      <label>Trailing Stop (aktif % / turun %) <span><input id="tmTs" placeholder="5" style="width:55px"> / −<input id="tmTd" placeholder="2" style="width:55px"></span></label>
    </div>
    <div class="acts"><button class="btn go" id="tmGo">⚡ Buka Tight</button><span class="spacer"></span><button class="btn" onclick="closeModal()">Tutup</button></div>`;
  $("#modal").classList.remove("hidden");
  $("#tmGo").onclick = async () => {
    await runTrade(r.chain, "tight-open", { pool: r.pool, symbol: r.symbol, usd: +$("#tmUsd").value, widthPct: +$("#tmW").value });
    closeModal();
  };
}

// ---- Portfolio + Auto Rules (TP / Trailing / Breakeven / Re-entry / Flip) ----
async function loadPortfolio(force = false) {
  const w = ($("#walletInput").value || "").trim();
  try {
    state.pf = await getJson(`/api/portfolio?chain=${encodeURIComponent(state.chain)}&wallet=${encodeURIComponent(w)}&force=${force ? 1 : 0}`);
    renderPortfolio();
  } catch (e) {
    $("#pfEmpty").textContent = "Gagal memuat portfolio: " + e.message;
  }
}

function renderPortfolio() {
  const pf = state.pf;
  if (!pf) return;
  $("#stNet").innerHTML = `Posisi <b>${fmtUsd(pf.netUsd)}</b>`;
  $("#stFees").innerHTML = `Fees <b class="pos">${fmtUsd(pf.feesUsd)}</b>`;
  $("#posCount").textContent = pf.rows.length;
  $("#posCount").classList.toggle("hidden", !pf.rows.length);
  $("#pfUpdated").textContent = `Update ${new Date(pf.t * 1000).toLocaleTimeString()}`;

  const balCards = Object.entries(pf.byChain || {}).map(([cid, info]) => {
    const b = info.balances || {};
    return `<div class="kpi"><small><span class="ctag ${cid}">${cid.toUpperCase()}</span> Wallet</small>
      <b>${b.quote != null ? fmtNum(b.quote) + " " + (b.quoteSymbol || "") : "--"}</b>
      <div class="sub">${b.native != null ? fmtNum(b.native) + " " + (b.nativeSymbol || "") : (info.wallet ? info.wallet.slice(0, 10) + "…" : "belum diisi di .env")}</div></div>`;
  }).join("");
  $("#pfSummary").innerHTML = `
    <div class="kpi"><small>Total Posisi</small><b>${fmtUsd(pf.netUsd)}</b><div class="sub">${pf.rows.length} aktif</div></div>
    <div class="kpi"><small>Unclaimed Fees</small><b class="pos">${fmtUsd(pf.feesUsd)}</b></div>
    <div class="kpi"><small>Total PnL</small><b class="${cls(pf.pnlUsd)}">${fmtUsd(pf.pnlUsd)}</b></div>
    ${balCards}`;

  $("#pfEmpty").classList.toggle("hidden", pf.rows.length > 0);
  const rules = (pf.auto && pf.auto.rules) || {};
  $("#pfBody").innerHTML = pf.rows.map(p => {
    const a = rules[state.chain === "all" ? `${p.chain}:${p.id}` : p.id] || {};
    const tpOpts = [0, 3, 5, 10, 20].map(v => `<option value="${v}" ${+a.tp === v ? "selected" : ""}>${v ? "TP +" + v + "%" : "TP: off"}</option>`).join("");
    const curTr = a.trailDrop ? `${a.trailStart || 0}:${a.trailDrop}` : "";
    const trOpts = [["", "Trail: off"], ["3:1.5", "Trail +3%/−1.5%"], ["5:2", "Trail +5%/−2%"], ["10:3", "Trail +10%/−3%"], ["15:5", "Trail +15%/−5%"]]
      .map(([v, l]) => `<option value="${v}" ${v === curTr ? "selected" : ""}>${l}</option>`).join("");
    const reOpts = [["hold", "Re-entry: off"], ["reentry", "Re-entry ≥+5%"]].map(([v, l]) => `<option value="${v}" ${(a.above || "hold") === v ? "selected" : ""}>${l}</option>`).join("");
    const flOpts = [["off", "Flip: off"], ["alert", "Flip: alert"], ["auto", "Flip: auto"]].map(([v, l]) => `<option value="${v}" ${(a.flip || "off") === v ? "selected" : ""}>${l}</option>`).join("");
    const tinfo = a.trailDrop && a.peakPnlPct != null ? `<div class="tbadge">peak ${fmtPct(a.peakPnlPct, 1, true)}${a.trailStopPct != null ? " · stop " + fmtPct(a.trailStopPct, 1, true) : ""}</div>` : "";
    return `<tr>
      <td><span class="ctag ${esc(p.chain)}">${esc(p.chain)}</span> <b>${esc(p.symbol)}</b><div class="sub">${esc(p.id)}</div></td>
      <td class="r"><b>${fmtUsd(p.valueUsd)}</b><div class="sub pos">+${fmtUsd(p.feesUsd)} fee</div></td>
      <td class="r"><b class="${cls(p.pnlUsd)}">${fmtUsd(p.pnlUsd)}</b><div class="sub ${cls(p.pnlPct)}">${fmtPct(p.pnlPct, 2, true)}</div></td>
      <td>
        <div class="autosels">
          <select class="tpsel" data-as="tp" data-c="${esc(p.chain)}" data-id="${esc(p.id)}">${tpOpts}</select>
          <select class="tpsel" data-as="trail" data-c="${esc(p.chain)}" data-id="${esc(p.id)}">${trOpts}</select>
          <select class="tpsel" data-as="above" data-c="${esc(p.chain)}" data-id="${esc(p.id)}">${reOpts}</select>
          <select class="tpsel" data-as="flip" data-c="${esc(p.chain)}" data-id="${esc(p.id)}">${flOpts}</select>
        </div>${tinfo}
      </td>
      <td>
        <button class="btn mini" data-pact="claim" data-c="${esc(p.chain)}" data-id="${esc(p.id)}">Claim</button>
        <button class="btn kill mini" data-pact="closeswap" data-c="${esc(p.chain)}" data-id="${esc(p.id)}">Close→USDC</button>
      </td>
    </tr>`;
  }).join("");
}

// ---- Swap Modal (Direct Shitcoin -> USDC via KyberSwap / Jupiter / Uniswap) ----
async function openSwap(chainArg, tokenArg) {
  const ch = chainArg && chainArg !== "all" ? chainArg : (state.chain === "all" ? "elysium" : state.chain);
  $("#modalCard").classList.remove("wide");
  $("#modalCard").innerHTML = `<h3>🔁 Swap → USDC</h3><p class="muted">Membaca saldo wallet ${esc(ch)}…</p>`;
  $("#modal").classList.remove("hidden");
  const d = await getJson(`/api/swap/tokens?chain=${encodeURIComponent(ch)}`).catch(e => ({ ok: false, error: e.message }));
  const tokens = d.tokens || [];
  let tok = tokenArg || (tokens[0] && tokens[0].token) || "";
  let pct = 100, slip = d.slippagePct || 1;

  function draw() {
    const opts = tokens.map(t => `<option value="${esc(t.token)}" ${t.token === tok ? "selected" : ""}>${esc(t.symbol)} · ${fmtNum(t.balance)}</option>`).join("");
    $("#modalCard").innerHTML = `
      <h3>🔁 Swap → USDC <span class="ctag ${esc(ch)}">${esc(ch.toUpperCase())}</span> <span class="muted">${esc(d.swapLabel || "")}</span></h3>
      <div class="aform">
        <label>Chain <select id="swCh">${["elysium", "rh", "solana"].map(c => `<option value="${c}" ${c === ch ? "selected" : ""}>${c.toUpperCase()}</option>`).join("")}</select></label>
        ${tokens.length ? `<label>Token Wallet <select id="swTok">${opts}</select></label>` : ""}
        <label>CA / Mint Token <input id="swCa" value="${esc(tok)}" placeholder="${ch === "solana" ? "Mint Solana…" : "0x… alamat kontrak shitcoin"}" spellcheck="false"></label>
        <label>Jumlah <span>${[25, 50, 75, 100].map(v => `<button class="btn mini ${v === pct ? "go" : ""}" data-sp="${v}">${v === 100 ? "MAX" : v + "%"}</button>`).join(" ")}</span></label>
        <label>Slippage (%) <span>${[0.5, 1, 3, 5].map(v => `<button class="btn mini ${v === slip ? "go" : ""}" data-ss="${v}">${v}%</button>`).join(" ")} <input id="swSlip" value="${slip}" style="width:55px"></span></label>
      </div>
      <div id="swQuote" class="swquote muted">${tok ? "Mengambil quote…" : "Pilih token atau paste CA untuk quote langsung → USDC."}</div>
      <div class="acts"><button class="btn go" id="swGo" ${tok ? "" : "disabled"}>Swap → USDC</button><span class="spacer"></span><button class="btn" onclick="closeModal()">Tutup</button></div>`;
    $("#swCh").onchange = e => openSwap(e.target.value, "");
    if ($("#swTok")) $("#swTok").onchange = e => { tok = e.target.value; $("#swCa").value = tok; quote(); };
    $("#swCa").oninput = e => { tok = e.target.value.trim(); $("#swGo").disabled = !tok; if (tok.length >= 32) quote(); };
    $("#swSlip").oninput = e => { slip = parseFloat(e.target.value) || 1; quote(); };
    $("#modalCard").querySelectorAll("[data-sp]").forEach(b => b.onclick = () => { pct = +b.dataset.sp; draw(); });
    $("#modalCard").querySelectorAll("[data-ss]").forEach(b => b.onclick = () => { slip = +b.dataset.ss; draw(); });
    $("#swGo").onclick = async () => {
      await runTrade(ch, "swap", { token: tok, amount: pct >= 100 ? "all" : pct + "%", slippage: slip });
      closeModal();
    };
    if (tok) quote();
  }

  async function quote() {
    const el = $("#swQuote");
    if (!el || !tok) return;
    el.textContent = "⏳ Mengambil quote…";
    const r = await getJson(`/api/swap/quote?chain=${encodeURIComponent(ch)}&token=${encodeURIComponent(tok)}&pct=${pct}&slippage=${slip}`).catch(e => ({ ok: false, error: e.message }));
    if (!$("#swQuote")) return;
    if (!r.ok || !r.kyber) {
      el.innerHTML = `<span class="warn">${esc(r.error || "Tidak ada quote")}</span>`;
      return;
    }
    el.innerHTML = `<div class="swbig">${fmtNum(r.amount)} → <b class="pos">${fmtNum(r.kyber.out)} ${esc(r.quote)}</b></div>
      <div>Min diterima: <b>${fmtNum(r.kyber.min)} ${esc(r.quote)}</b> (slippage ${r.slippagePct}%)</div>
      <div class="sub">Rute: ${esc((r.kyber.dexes || []).join(", ") || "aggregator")}</div>`;
  }
  draw();
}

// ---- Review Modal ----
async function openReview(days = 0) {
  $("#modalCard").classList.add("wide");
  $("#modalCard").innerHTML = `<h3>📊 Review &amp; Journal</h3><p class="muted">Memuat…</p>`;
  $("#modal").classList.remove("hidden");
  const r = await getJson(`/api/review?chain=${encodeURIComponent(state.chain)}&days=${days}`);
  const coins = (r.coins || []).map(c => `<tr><td><span class="ctag ${esc(c.chain)}">${esc(c.chain)}</span> <b>${esc(c.symbol)}</b></td><td class="r">${c.n}</td><td class="r ${cls(c.pnlUsd)}">${fmtUsd(c.pnlUsd)}</td><td class="r ${cls(c.avgPct)}">${fmtPct(c.avgPct, 2, true)}</td></tr>`).join("") || `<tr><td colspan="4" class="empty">Belum ada posisi yang tercatat di journal.</td></tr>`;
  $("#modalCard").innerHTML = `
    <h3>📊 Review Multi-Chain (${esc(state.chain.toUpperCase())})</h3>
    <div class="kpi-strip" style="padding:0;border:0;background:none;margin-bottom:10px">
      <div class="kpi"><small>Closed</small><b>${r.n}</b></div>
      <div class="kpi"><small>Total PnL</small><b class="${cls(r.pnlUsd)}">${fmtUsd(r.pnlUsd)}</b></div>
      <div class="kpi"><small>Win Rate</small><b>${fmtPct(r.winRatePct, 1)}</b></div>
      <div class="kpi"><small>Avg PnL</small><b class="${cls(r.avgPct)}">${fmtPct(r.avgPct, 2, true)}</b></div>
    </div>
    <table><thead><tr><th>KOIN</th><th class="r">TRADES</th><th class="r">PNL $</th><th class="r">AVG %</th></tr></thead><tbody>${coins}</tbody></table>
    <div class="acts">
      <a class="btn" href="/api/journal.csv?chain=${encodeURIComponent(state.chain)}" target="_blank">⬇ Export CSV</a>
      <span class="spacer"></span>
      <button class="btn" onclick="closeModal()">Tutup</button>
    </div>`;
}

// ---- Settings & Auto Limits ----
async function openSettings() {
  const ch = state.chain === "all" ? "elysium" : state.chain;
  $("#modalCard").classList.add("wide");
  const d = await getJson(`/api/settings?chain=${encodeURIComponent(ch)}`);
  const fields = (d.form || []).map(f => {
    let inp = "";
    if (f.kind === "bool") inp = `<input type="checkbox" data-sp="${esc(f.path)}" ${f.value ? "checked" : ""}>`;
    else if (f.kind === "select") inp = `<select data-sp="${esc(f.path)}">${f.options.map(o => `<option value="${esc(o)}" ${o === f.value ? "selected" : ""}>${esc(o)}</option>`).join("")}</select>`;
    else inp = `<input data-sp="${esc(f.path)}" value="${f.value ?? ""}" style="width:110px">`;
    return `<label><span><small class="muted">[${esc(f.group)}]</small> ${esc(f.label)}</span>${inp}</label>`;
  }).join("");
  $("#modalCard").innerHTML = `
    <h3>⚙ Settings · <span class="ctag ${esc(ch)}">${esc(ch.toUpperCase())}</span></h3>
    <div class="aform">${fields}</div>
    <div class="acts"><button class="btn go" id="sSave">Simpan</button><button class="btn kill" id="sReset">Reset default</button><span class="spacer"></span><button class="btn" onclick="closeModal()">Tutup</button></div>`;
  $("#modal").classList.remove("hidden");
  $("#sSave").onclick = async () => {
    const changes = {};
    $("#modalCard").querySelectorAll("[data-sp]").forEach(el => { changes[el.dataset.sp] = el.type === "checkbox" ? el.checked : el.value; });
    const r = await postJson("/api/settings", { chain: ch, changes });
    if (r.ok) { toast("Settings tersimpan"); closeModal(); loadPools(true); } else alert(r.error);
  };
  $("#sReset").onclick = async () => {
    await postJson("/api/settings/reset", { chain: ch });
    toast("Settings di-reset"); closeModal(); loadPools(true);
  };
}

async function openAutoLimits() {
  const ch = state.chain === "all" ? "elysium" : state.chain;
  const d = await getJson(`/api/auto?chain=${encodeURIComponent(ch)}`);
  const g = d.global || {};
  $("#modalCard").classList.add("wide");
  $("#modalCard").innerHTML = `
    <h3>⚙ Auto Limits · <span class="ctag ${esc(ch)}">${esc(ch.toUpperCase())}</span></h3>
    <div class="aform">
      <label>Re-entry jika harga di atas range ≥ (%) <input id="gRe" value="${g.reentryAbovePct ?? 5}" style="width:80px"></label>
      <label>Re-entry wajib lolos Entry Check <input type="checkbox" id="gEntry" ${g.respectEntryCheck === false ? "" : "checked"}></label>
      <label>Tahan di luar range (dtk) <input id="gHold" value="${g.holdSec ?? 120}" style="width:80px"></label>
      <label>Cooldown antar aksi (dtk) <input id="gCool" value="${g.cooldownSec ?? 600}" style="width:80px"></label>
      <label>Maks aksi / posisi / hari <input id="gMax" value="${g.maxPerDay ?? 6}" style="width:80px"></label>
      <label>Maks nilai posisi ($) <input id="gNot" value="${g.maxNotionalUsd ?? 2000}" style="width:80px"></label>
    </div>
    <div class="acts">
      <button class="btn go" id="gSave">Simpan</button>
      <button class="btn ${g.paused ? "go" : "kill"}" id="gPause">${g.paused ? "▶ Lanjutkan Auto" : "⏸ Jeda Semua Auto"}</button>
      <span class="spacer"></span><button class="btn" onclick="closeModal()">Tutup</button>
    </div>`;
  $("#modal").classList.remove("hidden");
  $("#gSave").onclick = async () => {
    await postJson("/api/auto/global", { chain: ch, reentryAbovePct: $("#gRe").value, respectEntryCheck: $("#gEntry").checked, holdSec: $("#gHold").value, cooldownSec: $("#gCool").value, maxPerDay: $("#gMax").value, maxNotionalUsd: $("#gNot").value });
    toast("Auto limits tersimpan"); closeModal();
  };
  $("#gPause").onclick = async () => {
    await postJson("/api/auto/global", { chain: ch, paused: !g.paused });
    toast(g.paused ? "Auto dilanjutkan" : "Auto dijeda"); closeModal();
  };
}

// ---- Trade & Activity Feed ----
async function runTrade(chain, action, params) {
  const r = await postJson(`/api/trade/${action}`, { chain, ...params });
  loadActivity();
  toast(r.ok ? (r.dryRun ? `🧪 Simulasi ${action} OK` : `✓ ${action} berhasil`) : `✗ ${r.error || "gagal"}`);
  return r;
}

async function loadActivity() {
  try {
    const d = await getJson(`/api/activity?chain=all`, 8000);
    const items = (d.items || []).slice(0, 8);
    const el = $("#actPanel");
    el.classList.toggle("hidden", !items.length);
    if (!items.length) return;
    const head = `<div class="acth" id="actHead">📡 <b>Aktivitas</b> <span class="muted">${d.running ? d.running + " jalan" : "selesai"}</span><span class="spacer"></span>${d.running ? "" : `<button class="linkbtn" id="actClear">hapus</button>`}<span>${state.actOpen ? "▾" : "▸"}</span></div>`;
    el.innerHTML = head + (state.actOpen ? `<div class="actlist">${items.map(a => `
      <div class="actitem"><div class="actt"><span class="ctag ${esc(a.chain)}">${esc(a.chain)}</span><b>${esc(a.title)}</b><span class="spacer"></span><span class="${a.status === "failed" ? "neg" : a.status === "done" ? "pos" : "warn"}">${esc(a.status)}</span></div>
      ${(a.steps || []).slice(-4).map(s => `<div class="acts1">• ${esc(s.msg)}</div>`).join("")}
      ${a.result && a.result.note ? `<div class="acts1 pos">${esc(a.result.note)}</div>` : ""}
      ${a.result && a.result.error ? `<div class="acts1 neg">${esc(a.result.error)}</div>` : ""}</div>`).join("")}</div>` : "");
    $("#actHead").onclick = e => {
      if (e.target.id === "actClear") return postJson("/api/activity/clear", {}).then(loadActivity);
      state.actOpen = !state.actOpen; store.set("actOpen", state.actOpen); loadActivity();
    };
  } catch {}
}

// ---- Event Wiring ----
document.querySelectorAll("#chainBar button").forEach(b => b.onclick = () => setChain(b.dataset.c));
document.querySelectorAll(".tab, #bottomNav button[data-view]").forEach(b => b.onclick = () => setView(b.dataset.view));
document.querySelectorAll("#modeBar button").forEach(b => b.onclick = () => setMode(b.dataset.m));
document.querySelectorAll("#winBar button").forEach(b => b.onclick = () => {
  state.win = b.dataset.w; store.set("win", state.win);
  document.querySelectorAll("#winBar button").forEach(x => x.classList.toggle("on", x === b));
  renderPools();
});
document.querySelectorAll("#poolsTable th[data-sort]").forEach(th => th.onclick = () => {
  const k = th.dataset.sort;
  state.sort = { key: k, desc: state.sort.key === k ? !state.sort.desc : k !== "symbol" };
  store.set("sort", state.sort); renderPools();
});
$("#q").oninput = renderPools;
$("#tvlFilter").onchange = renderPools;
$("#hideSkip").onchange = renderPools;
$("#swapTopBtn").onclick = () => openSwap();
$("#pfSwapBtn").onclick = () => openSwap();
$("#mobSwap").onclick = () => openSwap();
$("#reviewTopBtn").onclick = () => openReview();
$("#pfReviewBtn").onclick = () => openReview();
$("#mobReview").onclick = () => openReview();
$("#setTopBtn").onclick = openSettings;
$("#pfAutoBtn").onclick = openAutoLimits;
$("#pfCleanupBtn").onclick = () => runTrade(state.chain === "all" ? "elysium" : state.chain, "cleanup", {});
$("#loadWalletBtn").onclick = () => loadPortfolio(true);
$("#refreshBtn").onclick = () => { loadPools(true); loadPortfolio(true); loadActivity(); };
$("#tApply").onclick = loadTight;

$("#poolsBody").addEventListener("click", async e => {
  const star = e.target.closest("[data-star]");
  if (star) {
    e.stopPropagation();
    const [ch, pool] = star.dataset.star.split(":");
    const r = await postJson("/api/watchlist", { chain: ch, pool });
    state.watch = new Set(r.items || []);
    renderPools();
    return;
  }
  const zb = e.target.closest("[data-zap]");
  if (zb) {
    e.stopPropagation();
    const r = (state.pools.rows || []).find(x => x.pool === zb.dataset.zap && x.chain === zb.dataset.chain);
    if (r) runTrade(r.chain, "open", { pool: r.pool, symbol: r.symbol, usd: 400 });
    return;
  }
  const tr = e.target.closest("tr[data-pool]");
  if (tr && state.pools) {
    const r = (state.pools.rows || []).find(x => x.pool === tr.dataset.pool && x.chain === tr.dataset.chain);
    if (r) { renderDetail(r); renderPools(); }
  }
});

document.addEventListener("change", async e => {
  const s = e.target.closest("[data-as]");
  if (!s) return;
  const body = { chain: s.dataset.c, id: s.dataset.id, merge: true };
  if (s.dataset.as === "tp") body.tp = +s.value || "";
  else if (s.dataset.as === "trail") {
    const [ts, td] = (s.value || "").split(":");
    body.trailStart = ts ? +ts : ""; body.trailDrop = td ? +td : "";
  } else if (s.dataset.as === "above") body.above = s.value;
  else if (s.dataset.as === "flip") body.flip = s.value;
  const r = await postJson("/api/auto/rule", body);
  if (r.ok) { toast("Rule auto tersimpan"); loadPortfolio(); } else alert(r.error);
});

document.addEventListener("click", e => {
  const b = e.target.closest("[data-pact]");
  if (b) runTrade(b.dataset.c, b.dataset.pact, { id: b.dataset.id });
});

document.addEventListener("keydown", e => {
  if (e.key === "Escape") return closeModal();
  if (/INPUT|SELECT|TEXTAREA/.test(document.activeElement.tagName)) return;
  if (e.key === "/") { e.preventDefault(); $("#q").focus(); }
  if (e.key === "1") setChain("all");
  if (e.key === "2") setChain("elysium");
  if (e.key === "3") setChain("rh");
  if (e.key === "4") setChain("solana");
});

// ---- Boot ----
(async function boot() {
  state.cfg = await getJson("/api/config");
  $("#ver").textContent = state.cfg.version || "";
  if (state.cfg.practice) {
    $("#practiceChip").classList.remove("hidden");
    $("#practiceBar").classList.remove("hidden");
  }
  const wl = await getJson("/api/watchlist").catch(() => ({ items: [] }));
  state.watch = new Set(wl.items || []);
  setChain(state.chain);
  setView(state.view);
  loadActivity();
  setInterval(loadActivity, 5000);
})();

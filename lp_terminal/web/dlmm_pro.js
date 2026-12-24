/* DLMM Pro section inside Solana: pools, one watched wallet, paper races against regular DLMM.
   Watch-only. Nothing here can send a transaction. Server side: dlmm_pro/api.py. */
window.DlmmPro = (function () {
  const TABS = { pools: "Pool", wallets: "Wallet", pf: "Portfolio", arena: "Arena" }, SORT = { fee24: "Fee 24 jam", fee4: "Fee 4 jam", tvl: "TVL", vol: "Volume" };
  const LEVEL = { OPEN: "Layak", CAREFUL: "Hati-hati", WAIT: "Tunggu", SKIP: "Lewati" };
  const ENDED = { "max-hold": "Selesai: batas waktu", "stop-loss": "Selesai: stop loss", manual: "Ditutup manual" };
  let tab = "pools", shown = false, timer = null, seq = 0, sort = "fee24", all = false, open = null, armed = null, preset = 0, copied = null;
  const got = { pools: null, pf: null, arena: null, pool: null }, bad = {};
  const root = () => document.querySelector("#viewPro"), at = s => root().querySelector(s);
  const ok = v => v != null && isFinite(v);
  const pct = (v, d = 1) => ok(v) ? (v < 0 ? "−" : "") + Math.abs(v).toLocaleString("en-US", { minimumFractionDigits: d, maximumFractionDigits: d }) + "%" : "--";
  const spct = v => (v > 0 ? "+" : "") + pct(v);
  const usd = v => ok(v) ? (v < 0 ? "−" : "") + (Math.abs(v) < 0.005 ? "$0" : fmtUsd(Math.abs(v))) : "--";
  const signed = v => ok(v) ? (v > 0.005 ? "+" : "") + usd(v) : "--";
  const tone = v => v > 0.005 ? "pos" : v < -0.005 ? "neg" : "";
  const hours = h => !ok(h) ? "--" : h < 1 ? Math.round(h * 60) + " mnt" : h < 48 ? h.toFixed(1) + " jam" : (h / 24).toFixed(1) + " hari";
  const fee = v => Number(v.toFixed(3)) + "%";
  const saved = { get wallet() { try { return localStorage.getItem("lpterm.proWallet") || ""; } catch (e) { return ""; } }, set wallet(v) { try { localStorage.setItem("lpterm.proWallet", v); } catch (e) {} } };
  const post = (path, body) => getJson("/api/pro/" + path, { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body) }, 75000);
  const URLS = { pools: f => "pools" + (f ? "?force=1" : ""), arena: () => "arena", pool: () => "pool?pool=" + encodeURIComponent(open),
    pf: f => "portfolio?" + new URLSearchParams({ ...(saved.wallet ? { wallet: saved.wallet } : {}), ...(f ? { force: 1 } : {}) }) };

  const skeleton = what => `<div aria-busy="true" class="pa-sec"><p class="pa-note" role="status">Memuat ${what}…</p>${'<div class="pa-skel"></div>'.repeat(4)}</div>`;
  const failed = msg => `<div class="pa-state err" role="alert"><p>${esc(msg)}</p><button class="btn" data-do="retry">Coba lagi</button></div>`;
  const stale = d => d.stale ? `<p class="pa-note warn" role="alert">${esc(d.error)} Ini data ${hours((Date.now() / 1000 - d.t) / 3600)} lalu.</p>` : "";
  const table = (head, rows, label) => `<table class="pa-table" aria-label="${esc(label)}"><thead><tr>${head.map(h => `<th scope="col">${h}</th>`).join("")}</tr></thead><tbody>${rows.join("")}</tbody></table>`;
  const cell = (label, html, cls = "") => `<td class="n" data-l="${label}"><span class="${cls}">${html}</span></td>`;

  const W = DlmmProWallets({ ok, pct, spct, usd, signed, tone, hours, table, cell, post, reload: () => { paint(); load(now()); }, load: () => load(now()),
    fresh: k => { got[k] = null; bad[k] = null; paint(); scrollTo(0, 0); load(k); }, paper: (pool, p) => openPool(pool, p) });
  Object.assign(URLS, W.urls);
  const now = () => open ? "pool" : tab === "wallets" ? W.key() : tab;

  function shell() {
    if (at("#dpTabs")) return;
    root().innerHTML = `<div class="pa"><div class="pa-head"><h2>DLMM Pro</h2><span class="pa-src sample">BETA</span><span class="pa-src paper">CUMA PANTAU</span><span class="spacer"></span>
        <button class="btn" data-do="refresh">Refresh</button></div>
      <div class="pa-head"><div class="seg" id="dpTabs" role="group" aria-label="Bagian DLMM Pro">${Object.entries(TABS).map(([k, v]) => `<button data-t="${k}">${v}</button>`).join("")}</div></div>
      <div id="dpMain" class="pa-sec"></div></div>`;
    root().addEventListener("click", click);
    root().addEventListener("submit", e => { e.preventDefault(); if (e.target.id === "dpWallet") setWallet(); W.submit(e); });
    root().addEventListener("change", e => { if (W.change(e)) return; if (e.target.id === "dpSort") { sort = e.target.value; paint(); } if (e.target.id === "dpAll") { all = e.target.checked; paint(); } });
  }

  function show(on) {
    shown = on;
    clearInterval(timer);
    if (!on || !root()) return;
    shell(); go(tab);
    // Refresh only while someone looks, never under a field that is being filled in.
    timer = setInterval(() => { if (!document.hidden && !open && !root().querySelector(":is(input:not([type=checkbox]),select):focus")) load(now()); }, 60000);
  }
  function go(t) {
    tab = t; open = null; armed = null; copied = null; W.reset();
    root().querySelectorAll("[data-t]").forEach(b => { b.classList.toggle("on", b.dataset.t === t); b.setAttribute("aria-pressed", b.dataset.t === t); });
    paint(); load(now());
  }
  async function load(what, force) {
    const n = ++seq;
    try {
      const d = await getJson("/api/pro/" + URLS[what](force), null, 45000);
      if (n !== seq) return;
      if (!d.ok) throw Error(d.error || "Jawaban server nggak lengkap.");
      got[what] = d; bad[what] = null;
    } catch (e) { if (n !== seq) return; bad[what] = e.message || String(e); }
    if (shown) paint();
  }

  function paint() {
    const what = now(), d = got[what], y = scrollY;
    const body = d ? (bad[what] ? `<p class="pa-note warn" role="alert">Gagal refresh: ${esc(bad[what])} Ini data terakhir.</p>` : "") + { pools, pf, arena, pool, ...W.views }[what](d)
      : bad[what] ? failed(bad[what]) : skeleton({ pools: "daftar pool", pf: "posisi", arena: "race", pool: "detail pool", ...W.names }[what]);
    at("#dpMain").innerHTML = body;
    scrollTo(0, y);
  }

  // ---------------------------------------------------------------- pools
  const SORT_BY = { fee24: r => r.feePctDay["24h"], fee4: r => r.feePctDay["4h"], tvl: r => r.tvlUsd, vol: r => r.vol["24h"] };
  function pools(d) {
    const good = d.rows.filter(r => r.verdict.level === "OPEN" || r.verdict.level === "CAREFUL");
    const rows = (all ? d.rows : good).slice().sort((a, b) => (SORT_BY[sort](b) ?? -1) - (SORT_BY[sort](a) ?? -1)), s = d.stats;
    const line = r => `<tr><td><button class="dp-coin" data-pool="${esc(r.pool)}">${esc(r.symbol)} / ${esc(r.quoteSymbol)}</button></td>
      ${cell("TVL", usd(r.tvlUsd))}${cell("Fee pool", fee(r.lpFeePct))}${cell("Fee/hari, 24 jam", pct(r.feePctDay["24h"]))}${cell("Fee/hari, 4 jam", pct(r.feePctDay["4h"]))}${cell("Volume 24 jam", usd(r.vol["24h"]))}${cell("Umur", hours(r.ageHours))}
      <td data-l="Status"><span class="dp-lv ${esc(r.verdict.level)}">${LEVEL[r.verdict.level] || esc(r.verdict.level)}</span></td></tr>`;
    return `${stale(d)}<p class="pa-answer">${good.length} dari ${d.rows.length} pool lolos filter.</p>
      <p class="pa-note">${s ? `Seluruh DLMM Pro: TVL ${usd(s.tvlUsd)}, volume 24 jam ${usd(s.vol24hUsd)}, fee ${usd(s.fee24hUsd)}. ` : ""}Lolos kalau TVL minimal ${usd(d.gates.minTvlUsd)} dan fee minimal ${d.gates.minFeePctDay}% per hari. Fee/hari dibagi TVL sekarang, jadi bisa kelihatan tinggi kalau TVL baru turun.</p>
      <div class="pa-form"><label>Urutkan<select id="dpSort">${Object.entries(SORT).map(([k, v]) => `<option value="${k}" ${k === sort ? "selected" : ""}>${v}</option>`).join("")}</select></label>
        <label class="chk"><input type="checkbox" id="dpAll" ${all ? "checked" : ""}> Tampilkan semua pool</label></div>
      ${rows.length ? table(["Koin", "TVL", "Fee pool", "Fee/hari, 24 jam", "Fee/hari, 4 jam", "Volume 24 jam", "Umur", "Status"], rows.map(line), "Pool DLMM Pro")
        : `<div class="pa-state"><p>${d.rows.length ? "Belum ada pool yang lolos filter sekarang." : "API Meteora belum ngasih pool."}</p>${d.rows.length ? '<button class="btn" data-do="all">Tampilkan semua pool</button>' : ""}</div>`}`;
  }

  // ---------------------------------------------------------------- one pool
  function pool(d) {
    const r = d.row, t = d.twin, avg = (days, x) => days.length && x.tvlUsd ? days.reduce((a, b) => a + b.feesUsd, 0) / days.length / x.tvlUsd * 100 : null;
    const pair = (label, a, b) => `<tr><td>${label}</td>${cell("DLMM Pro", a)}${cell("DLMM biasa", t ? b() : "--")}</tr>`;
    const day = d.days.map(x => { const o = d.twinDays.find(z => z.t === x.t); return `<tr><td>${new Date(x.t * 1000).toLocaleDateString("id-ID", { day: "numeric", month: "short", timeZone: "UTC" })}</td>${cell("DLMM Pro", usd(x.feesUsd))}${cell("DLMM biasa", o ? usd(o.feesUsd) : "--")}</tr>`; }).reverse();
    const presets = copied ? [copied, ...d.presets] : d.presets, f = presets[preset] || presets[0];
    return `<div class="pa-head"><button class="btn" data-do="back">← ${tab === "pools" ? "Daftar pool" : "Kembali"}</button><h2>${esc(r.symbol)} / ${esc(r.quoteSymbol)}</h2><span class="dp-lv ${esc(r.verdict.level)}">${LEVEL[r.verdict.level] || esc(r.verdict.level)}</span><a href="${esc(r.url)}" target="_blank" rel="noopener">Solscan ↗</a></div>
      <ul class="dp-list">${[...r.verdict.reasons, ...r.verdict.info].map(x => `<li class="${x.ok ? "pos" : x.flag ? "warn" : "neg"}">${x.ok ? "✓" : "•"} ${esc(x.text)}</li>`).join("")}</ul>
      <div class="pa-sec"><h3>Dibanding DLMM biasa</h3>${t ? "" : `<p class="pa-note">Koin ini nggak punya pool DLMM biasa yang sepadan (quote sama, TVL di atas $500).</p>`}${d.notes.map(n => `<p class="pa-note warn">${esc(n)}</p>`).join("")}
        ${table(["", "DLMM Pro", "DLMM biasa"], [pair("TVL", usd(r.tvlUsd), () => usd(t.tvlUsd)), pair("Fee pool", fee(r.lpFeePct), () => fee(t.lpFeePct)), pair("Volume 24 jam", usd(r.vol["24h"]), () => usd(t.vol["24h"])),
          pair("Fee/hari, 24 jam", pct(r.feePctDay["24h"]), () => pct(t.feePctDay["24h"])), pair("Fee/hari, 4 jam", pct(r.feePctDay["4h"]), () => pct(t.feePctDay["4h"])), pair("Fee/hari, rata-rata 7 hari", pct(avg(d.days, r)), () => pct(avg(d.twinDays, t)))], "Pro lawan DLMM biasa")}</div>
      ${day.length ? `<div class="pa-sec"><h3>Fee pool per hari (UTC)</h3>${table(["Tanggal", "DLMM Pro", "DLMM biasa"], day, "Fee per hari")}</div>` : ""}
      <div class="pa-sec"><h3>Coba tanpa uang</h3><div class="pa-head"><div class="seg" role="group" aria-label="Preset">${presets.map((p, i) => `<button data-preset="${i}" class="${p === f ? "on" : ""}" aria-pressed="${p === f}">${esc(p.name)}</button>`).join("")}</div></div><p class="pa-note">${esc(f.note)}</p><div class="pa-form"><label>Modal ($)<input class="sm" id="dpUsd" type="number" min="1" step="50" value="${f.usd}"></label><label>Mulai −%<input class="sm" id="dpTop" type="number" min="0" max="90" value="${f.top}"></label>
        <label>Bottom −%<input class="sm" id="dpBot" type="number" min="1" max="95" value="${f.bottom}"></label><label>Slice<input class="sm" id="dpN" type="number" min="1" max="10" value="${f.slices}"></label>
        <label>Maks tahan (menit)<input class="sm" id="dpHold" type="number" min="10" max="10080" step="5" value="${f.holdMinutes}"></label><label>Stop loss (%)<input class="sm" id="dpSl" type="number" min="0.5" max="95" step="0.5" placeholder="mati" value="${f.stopLossPct ?? ""}"></label>
        <button class="btn primary" data-do="race">Mulai race paper</button><button class="btn" data-do="sim">Simulasi buka posisi</button></div>
        <p class="pa-note">Race paper jalan bareng di DLMM Pro dan DLMM biasa: modal, range, batas waktu, dan stop loss sama. Hasilnya ngikutin candle 5 menit. Simulasi nanya ke chain apakah wallet DLMM Pro lu bisa buka posisi ini. Dua-duanya nggak ngirim transaksi.</p>
        <p id="dpMsg" class="pa-note" role="status"></p></div>`;
  }
  const form = () => ({ pool: open, usd: +at("#dpUsd").value, top: +at("#dpTop").value, bottom: +at("#dpBot").value, slices: +at("#dpN").value, holdMinutes: +at("#dpHold").value, stopLossPct: at("#dpSl").value === "" ? null : +at("#dpSl").value, ...(saved.wallet ? { wallet: saved.wallet } : {}) });
  async function run(button, path, wait, done) {
    const here = open, say = (html, cls = "") => { const m = open === here && at("#dpMsg"); if (m) { m.className = "pa-note " + cls; m.innerHTML = html; } };
    const all = [...root().querySelectorAll('[data-do="race"],[data-do="sim"]')];
    const body = form();
    all.forEach(b => b.disabled = true); say(wait);
    try { const d = await post(path, body); if (!d.ok) throw Error(d.error || "gagal"); say(...done(d)); }
    catch (e) { say("✗ " + esc(e.message || e), "neg"); }
    finally { all.forEach(b => b.disabled = false); }
  }
  function simText(d) {
    if (!d.open.ok) return [`✗ Belum bisa: ${esc(d.open.text)}`, "neg"];
    if (!d.deposit.ok) return [`Posisinya bisa dibuka dari wallet ini, tapi isi modalnya belum lolos: ${esc(d.deposit.text)}`, "warn"];
    return [`✓ Lolos. Wallet ini bisa buka ${d.slices} slice dan isi ${usd(d.usd)} dalam satu transaksi. Nggak ada yang dikirim.`, "pos"];
  }

  // ---------------------------------------------------------------- portfolio
  const walletForm = (d, note) => `<form class="pa-form" id="dpWallet"><label class="dp-grow">Alamat wallet DLMM Pro<input class="dp-addr" id="dpAddr" autocomplete="off" spellcheck="false" placeholder="Alamat, bukan private key" value="${esc(saved.wallet || d?.wallet || "")}"></label><button class="btn primary">Lihat posisi</button></form><p class="pa-note" id="dpAddrMsg" role="status">${note}</p>`;
  function pf(d) {
    const own = "Dari sini cuma kesimpan di browser ini. Biar permanen, isi <b>DLMM_PRO_WALLET</b> di .env. Wallet Solana lu yang biasa nggak ikut kepakai.";
    if (d.needsWallet) return `<p class="pa-answer">Wallet DLMM Pro belum diisi.</p>${walletForm(d, own)}`;
    const t = d.total, c = d.closed;
    const line = r => `<tr><td><button class="dp-coin" data-pool="${esc(r.pool)}">${esc(r.symbol)}</button></td>
      ${cell("Nilai", usd(r.valueUsd))}${cell("Modal", usd(r.depositUsd))}${cell("Fee belum diklaim", usd(r.unclaimedUsd))}${cell("PnL", `${signed(r.pnlUsd)} <small>${ok(r.pnlPct) ? spct(r.pnlPct) : ""}</small>`, tone(r.pnlUsd))}
      ${cell("Range", ok(r.loPct) ? `${spct(r.loPct)} … ${spct(r.hiPct)}` : "--")}${cell("Slice", r.slices)}<td data-l="Status"><span class="${r.inRange ? "pos" : "warn"}">${r.inRange ? "Dalam range" : "Di luar range"}</span></td></tr>`;
    return `${stale(d)}<p class="pa-answer">${d.rows.length ? `${d.rows.length} posisi terbuka, nilai ${usd(t.valueUsd)}.` : "Nggak ada posisi terbuka."}</p>
      <div class="dp-facts"><span><small>PnL posisi terbuka</small><b class="${tone(t.pnlUsd)}">${signed(t.pnlUsd)}</b></span><span><small>Fee belum diklaim</small><b>${usd(t.unclaimedUsd)}</b></span>
        <span><small>PnL ${c.positions} posisi selesai</small><b class="${tone(c.pnlUsd)}">${signed(c.pnlUsd)}</b></span><span><small>Fee dari posisi selesai</small><b>${usd(c.feesUsd)}</b></span></div>
      ${d.notes.map(n => `<p class="pa-note warn">${esc(n)}</p>`).join("")}
      ${d.rows.length ? table(["Koin", "Nilai", "Modal", "Fee belum diklaim", "PnL", "Range dari harga", "Slice", "Status"], d.rows.map(line), "Posisi DLMM Pro") : `<div class="pa-state"><p>Posisi yang lu buka di web Meteora bakal muncul di sini.</p></div>`}
      <p class="pa-note">Angka dari API Meteora. PnL udah termasuk fee.</p>${walletForm(d, own)}`;
  }
  function setWallet() {
    const v = at("#dpAddr").value.trim();
    if (v && !/^[1-9A-HJ-NP-Za-km-z]{32,44}$/.test(v)) {
      // A pasted private key must not stay on screen or reach storage.
      at("#dpAddr").value = "";
      at("#dpAddrMsg").className = "pa-note neg"; at("#dpAddrMsg").textContent = "Itu bukan alamat wallet Solana, jadi gue kosongin lagi dan nggak disimpan. Jangan pernah tempel private key di sini.";
      return;
    }
    saved.wallet = v; got.pf = null; bad.pf = null; paint(); load("pf", true);
  }

  // ---------------------------------------------------------------- arena
  function arena(d) {
    const side = x => x ? `${signed(x.netUsd)} <small>fee ${usd(x.feesUsd)}</small>` : "--";
    const line = r => `<tr><td>${esc(r.symbol)} / ${esc(r.quoteSymbol)}</td>${cell("Lama", hours(r.hours))}${cell("DLMM Pro", side(r.pro), r.pro ? tone(r.pro.netUsd) : "")}${cell("DLMM biasa", r.dlmm ? side(r.dlmm) : esc(r.twinNote || "--"), r.dlmm ? tone(r.dlmm.netUsd) : "")}
      ${cell("Selisih", signed(r.diffUsd), tone(r.diffUsd))}<td data-l="Status">${r.live ? `<button class="btn" data-stop="${esc(r.id)}">${armed === r.id ? "Yakin tutup?" : "Tutup race"}</button>` : ENDED[r.pro?.exit] || "Selesai"}${r.error ? ' <span class="neg">error</span>' : r.live && r.late ? ' <span class="warn">candle telat</span>' : ""}</td></tr>`;
    return `<p class="pa-answer">Lebih untung di DLMM Pro? ${esc(d.headline)}</p>
      <p class="pa-note">Tiap race pakai koin, modal, dan range yang sama di dua tempat. Semuanya paper: fee dihitung dari volume asli dengan model yang sama, jadi ini perkiraan, bukan hasil trading.${d.finished ? ` Selesai: ${d.finished} race, Pro menang ${d.wins}, total selisih ${signed(d.diffUsd)}.` : ""}</p>
      ${d.offline ? '<p class="pa-note warn">Mode offline: candle nggak diambil, race baru nggak bisa mulai.</p>' : ""}
      ${d.pending.map(p => `<div class="pa-race wait"><span><b>${esc(p.symbol)}</b><small>${usd(p.capitalUsd)}</small></span><span class="${p.failed ? "neg" : "muted"}">${esc(p.note)}</span><button class="btn" data-stop="${esc(p.id)}" data-now>Batalkan</button></div>`).join("")}
      ${d.rows.length ? table(["Koin", "Lama", "DLMM Pro", "DLMM biasa", "Selisih", "Status"], d.rows.map(line), "Race paper") : d.pending.length ? "" : `<div class="pa-state"><p>Belum ada race. Pilih pool, terus klik "Mulai race paper".</p><button class="btn" data-t="pools">Buka daftar pool</button></div>`}
      ${d.strategies.length ? `<div class="pa-sec"><h3>Strategi di DLMM Pro, race yang selesai</h3>${table(["Strategi", "Net PnL", "Fee", "Rata-rata dalam range", "Race"], d.strategies.map(s => `<tr><td>${esc(s.name)}</td>${cell("Net PnL", `${signed(s.netUsd)} <small>${spct(s.netPct)}</small>`, tone(s.netUsd))}${cell("Fee", usd(s.feesUsd))}${cell("Dalam range", pct(s.tirPct, 0))}${cell("Race", s.races)}</tr>`), "Strategi")}</div>` : ""}`;
  }
  async function stop(b) {
    const id = b.dataset.stop;
    if (!("now" in b.dataset) && armed !== id) { armed = id; paint(); return; }
    armed = null; b.disabled = true;
    try { const d = await post("race/close", { id }); if (!d.ok) throw Error(d.error); } catch (e) { bad.arena = e.message || String(e); return paint(); }
    load("arena");
  }

  function openPool(pool, like = null) {
    open = pool; copied = like; if (like) preset = 0;
    got.pool = null; bad.pool = null; paint(); scrollTo(0, 0); load("pool");
  }
  function click(e) {
    const b = e.target.closest("button");
    if (!b) return;
    if (b.dataset.t) return go(b.dataset.t);
    if (b.dataset.stop) return stop(b);
    if (b.dataset.preset) { preset = +b.dataset.preset; return paint(); }
    if (b.dataset.pool) return openPool(b.dataset.pool);
    if (tab === "wallets" && !open && W.click(b)) return;
    const what = b.dataset.do;
    if (what === "back") { if (copied) preset = 0; open = null; copied = null; seq++; paint(); load(now()); }
    if (what === "all") { all = true; paint(); }
    if (what === "retry" || what === "refresh") { const k = now(); if (!got[k]) { bad[k] = null; paint(); } load(k, true); }
    if (what === "race") run(b, "race", "Nyiapin race…", d => [`✓ Race dimulai. Hasilnya ada di Arena.${d.note ? " " + esc(d.note) : ""}`, "pos"]);
    if (what === "sim") run(b, "simulate", "Nanya ke chain…", simText);
  }
  return { show };
})();

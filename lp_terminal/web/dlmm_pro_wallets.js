/* DLMM Pro "Wallet" tab: public wallets, what they hold now, how they play, what tends to work.
   Watch-only. dlmm_pro.js owns loading and the page; this file only draws. Server side: dlmm_pro/wallets.py. */
window.DlmmProWallets = function (ctx) {
  const { ok, pct, spct, usd, signed, tone, hours, table, cell, post } = ctx;
  const VIEWS = { wList: "Daftar", wLive: "Posisi terbuka", wStats: "Analitik" };
  const LABEL = { good: ["Konsisten", "OPEN"], mixed: ["Campur", ""], bad: ["Rugi", "SKIP"], few: ["Data kurang", ""] };
  const SORT = { pnl: "PnL", win: "Pool untung", roi: "PnL per modal", worst: "Rugi terbesar paling kecil", positions: "Jumlah posisi", last: "Paling baru aktif" };
  const GROUP = { all: "Semua", good: "Konsisten untung", open: "Lagi buka posisi", fav: "Favorit", access: "Punya akses resmi", bad: "Rugi" };
  const GOOD = "Konsisten artinya: untung di atas $50 dan minimal 0,2% dari modal yang diputar, main di 10 pool atau lebih, dan tetap untung tanpa pool terbaiknya.";
  let view = "wList", sort = "pnl", group = "all", n = 50, q = "", days = 0, wallet = null, note = "";

  const short = w => w.slice(0, 4) + "…" + w.slice(-4);
  const mins = m => ok(m) ? (m < 1 ? "<1 mnt" : hours(m / 60)) : "--";
  const num = v => ok(v) ? Number(v).toLocaleString("en-US") : "--";
  const badge = l => { const [t, c] = LABEL[l] || ["Belum dianalisis", ""]; return `<span class="dp-lv ${c}">${t}</span>`; };
  const when = t => t ? hours(Math.max(0, Date.now() / 1000 - t) / 3600) + " lalu" : "--";
  const way = s => !ok(s) ? "--" : s > 0.98 ? "SOL/USDC doang" : s < 0.02 ? "Token doang" : "Dua sisi";
  const who = (w, extra = "") => `<button class="dp-coin dp-w" data-wallet="${esc(w)}">${short(esc(w))}</button>${extra}`;
  const star = (w, on) => `<button class="dp-star${on ? " on" : ""}" data-fav="${esc(w)}" aria-pressed="${on}" aria-label="Favorit ${short(esc(w))}" title="Favorit">${on ? "★" : "☆"}</button>`;
  // A paper race is a one-sided ladder below the price, so only positions like that can be copied.
  const copy = (p, hold) => p.quoteShare > 0.98 && p.depth >= 1 && p.depth <= 95 ? `<button class="btn" data-copy="${esc(p.pool)}" data-depth="${+p.depth}" data-slices="${+p.slices}" data-hold="${ok(hold) ? +hold : ""}">Coba di paper</button>` : `<span class="muted">Nggak bisa ditiru</span>`;

  function progress(s) {
    if (s.offline) return '<p class="pa-note warn">Mode offline: data wallet nggak di-update.</p>';
    return (s.analysed < s.tracked || !s.known ? `<p class="pa-note" role="status">${s.known ? `Baru ${s.analysed} dari ${s.tracked} wallet aktif yang selesai dianalisis. Sisanya nyusul sendiri, pertama kali butuh belasan menit.` : "Lagi ngambil daftar wallet. Pertama kali butuh sekitar setengah menit."}</p>` : "")
      + (s.problem ? `<p class="pa-note warn">${esc(s.problem)}</p>` : "");
  }
  const head = () => `<div class="pa-head"><div class="seg" role="group" aria-label="Bagian Wallet">${Object.entries(VIEWS).map(([k, v]) => `<button data-wv="${k}" class="${k === view ? "on" : ""}" aria-pressed="${k === view}">${v}</button>`).join("")}</div></div>`;
  const opts = (o, now) => Object.entries(o).map(([k, v]) => `<option value="${k}" ${k === now ? "selected" : ""}>${v}</option>`).join("");

  // ---------------------------------------------------------------- list
  function wList(d) {
    const s = d.status;
    const line = r => { const p = r.profile || {}; return `<tr><td><span class="dp-who">${star(r.wallet, r.fav)}${who(r.wallet)}${badge(r.profile?.label)}</span></td>
      ${cell("PnL", ok(p.pnl) ? `${signed(p.pnl)} <small>${spct(p.roi)}</small>` : "--", tone(p.pnl))}${cell("Pool untung", ok(p.win) ? `${pct(p.win, 0)} <small>dari ${num(p.pools)}</small>` : "--")}
      ${cell("Modal", usd(p.size))}${cell("Tahan", mins(p.hold))}${cell("Range", pct(p.depth, 0))}${cell("Rugi terbesar", ok(p.worstPct) ? spct(p.worstPct) : "--", p.worstPct <= -10 ? "neg" : "")}${cell("Lagi buka", r.open == null ? "--" : r.open)}</tr>`; };
    const custom = q.length >= 32 && !d.rows.length;
    return `${head()}<p class="pa-answer">${s.known ? `${num(s.known)} wallet pernah main di DLMM Pro, ${num(s.access)} punya akses resmi.` : "Daftar wallet belum ada."}</p>
      <p class="pa-note">Yang dianalisis: maksimal 500 wallet paling aktif, plus favorit lu. ${GOOD}${s.directoryMade ? ` Daftar publiknya dibuat ${when(Date.parse(s.directoryMade) / 1000)}${s.fromChain ? `, ${s.fromChain} wallet lagi ketemu langsung dari chain` : ""}.` : ""}</p>${progress(s)}
      <form class="pa-form" id="dpwFind"><label>Kelompok<select id="dpwGroup">${opts(GROUP, group)}</select></label><label>Urutkan<select id="dpwSort">${opts(SORT, sort)}</select></label>
        <label class="dp-grow">Cari alamat<input class="dp-addr" id="dpwQ" autocomplete="off" spellcheck="false" placeholder="Sebagian atau alamat lengkap" value="${esc(q)}"></label><button class="btn">Cari</button></form><p class="pa-note neg" id="dpwMsg" role="status">${esc(note)}</p>
      ${d.rows.length ? table(["Wallet", "PnL", "Pool untung", "Modal", "Tahan", "Range", "Rugi terbesar", "Lagi buka"], d.rows.map(line), "Wallet DLMM Pro")
        : `<div class="pa-state"><p>${custom ? "Wallet ini nggak ada di daftar." : group === "fav" ? "Belum ada favorit. Klik ☆ di wallet yang mau lu pantau." : s.known ? "Nggak ada wallet yang cocok." : "Datanya lagi diambil."}</p>${custom ? `<button class="btn" data-wallet="${esc(q)}">Buka wallet ini</button>` : ""}</div>`}
      ${d.total > d.rows.length ? `<button class="btn" data-more>Tampilkan lagi (${num(d.total - d.rows.length)} tersisa)</button>` : ""}
      <p class="pa-note">PnL dari API Meteora, udah termasuk fee tapi belum dipotong biaya transaksi dan slippage. Pool yang harganya ngaco nggak dihitung. Modal, tahan, range, dan rugi terbesar dari sampel posisi yang udah ditutup. Range itu jarak dari batas atas ke batas bawah.</p>`;
  }

  // ---------------------------------------------------------------- open now
  function wLive(d) {
    const s = d.status, all = d.read >= s.tracked;
    const line = p => `<tr><td><button class="dp-coin" data-pool="${esc(p.pool)}">${esc(p.symbol)}</button></td><td data-l="Wallet" class="n"><span class="dp-who">${p.fav ? "★ " : ""}${who(p.wallet)}${p.label === "good" ? badge("good") : ""}</span></td>
      ${cell("Modal", usd(p.depositUsd))}${cell("PnL", `${signed(p.pnlUsd)} <small>${ok(p.pnlPct) ? spct(p.pnlPct) : ""}</small>`, tone(p.pnlUsd))}${cell("Range dari harga", ok(p.loPct) ? `${spct(p.loPct)} … ${spct(p.hiPct)}` : "--")}
      ${cell("Slice", num(p.slices))}${cell("Umur", when(p.openedAt).replace(" lalu", ""))}<td data-l="Status"><span class="${p.inRange ? "pos" : "warn"}">${p.inRange ? "Dalam range" : "Di luar range"}</span></td><td data-l="Tiru">${copy(p)}</td></tr>`;
    return `${head()}<p class="pa-answer">${d.read ? `${num(d.total)} posisi terbuka dari ${num(d.read)} wallet yang udah dibaca.` : "Posisi terbuka lagi dibaca."}</p>
      <p class="pa-note">${all ? "" : `Masih baca ${num(s.tracked - d.read)} wallet lagi. `}Favorit dibaca ulang tiap 1 menit, sisanya tiap 5 menit, cuma selama tab ini dibuka.${d.oldest ? ` Data paling lama dari ${when(d.oldest)}.` : ""} Banyak wallet nutup posisi di bawah 10 menit, jadi sebagian bisa udah tutup.${d.failed ? ` ${d.failed} wallet gagal dibaca.` : ""}</p>${progress(s)}
      ${d.pools.length ? `<div class="pa-sec"><h3>Pool yang lagi rame</h3>${table(["Koin", "Wallet", "Konsisten", "Nilai", "Range biasanya", "Dalam range"], d.pools.map(p => `<tr><td><button class="dp-coin" data-pool="${esc(p.pool)}">${esc(p.symbol)}</button></td>${cell("Wallet", num(p.wallets))}${cell("Konsisten", num(p.good))}${cell("Nilai", usd(p.valueUsd))}${cell("Range biasanya", pct(p.depth, 0))}${cell("Dalam range", `${p.inRange} dari ${p.positions}`)}</tr>`), "Pool yang lagi rame")}</div>` : ""}
      ${d.rows.length ? `<div class="pa-sec"><h3>Semua posisi</h3>${table(["Koin", "Wallet", "Modal", "PnL", "Range dari harga", "Slice", "Umur", "Status", "Tiru"], d.rows.map(line), "Posisi terbuka")}${d.total > d.rows.length ? `<p class="pa-note">Yang tampil ${d.rows.length} teratas: favorit, konsisten, lalu yang paling baru dibuka.</p>` : ""}</div>` : `<div class="pa-state"><p>${all && s.tracked ? "Nggak ada posisi terbuka sekarang." : "Tunggu sebentar, daftarnya keisi bertahap."}</p></div>`}`;
  }

  // ---------------------------------------------------------------- analytics
  function wStats(d) {
    const g = d.compare.good, b = d.compare.bad, h = d.heavy, picks = d.cuts.filter(c => c.best && c.key !== "fee");
    const row = (name, f) => `<tr><td>${name}</td>${cell("Konsisten", g.n ? f(g) : "--")}${cell("Rugi", b.n ? f(b) : "--")}</tr>`;
    return `${head()}<div class="pa-head"><div class="seg" role="group" aria-label="Periode">${[[0, "Semua"], [7, "7 hari"]].map(([k, v]) => `<button data-days="${k}" class="${k === days ? "on" : ""}" aria-pressed="${k === days}">${v}</button>`).join("")}</div></div>
      <p class="pa-answer">${picks.length ? "Hasil tengah paling tinggi sejauh ini: " + picks.map(c => `${c.name.toLowerCase()} ${esc(c.best)}`).join(", ") + "." : d.cuts.some(c => c.rows.some(r => r.enough)) ? "Belum ada cara main yang jelas lebih untung." : "Datanya belum cukup buat nyimpulin."}</p>
      <p class="pa-note">Dari ${num(d.positions)} posisi selesai di ${num(d.wallets)} wallet, tanpa pool SOL/USDC. Selisih antar kelompok biasanya kecil dan ini hasil masa lalu, jadi pakai buat bahan tes di paper, bukan patokan.</p>${picks.length ? `<p class="pa-note"><b>Risikonya:</b> satu dari sepuluh posisi hasilnya segini atau lebih jelek: ${picks.map(c => `${c.name.toLowerCase()} ${esc(c.best)} ${spct(c.rows.find(r => r.best).bad10)}`).join(", ")}.</p>` : ""}${progress(d.status)}
      ${h.n ? `<p class="pa-note"><b>Rugi besar yang nentuin hasil:</b> ${pct(h.pct)} posisi rugi 10% atau lebih, totalnya ${signed(h.usd)}. PnL semua posisi digabung ${signed(d.pnlUsd)}.</p>` : ""}
      <div class="pa-sec"><h3>Konsisten lawan rugi</h3>${table(["Biasanya", `Konsisten (${g.n})`, `Rugi (${b.n})`], [row("Modal per posisi", x => usd(x.size)), row("Lama tahan", x => mins(x.hold)), row("Dalamnya range", x => pct(x.depth, 0)), row("Slice", x => num(x.slices)), row("Umur pool waktu masuk", x => hours(x.poolAge)), row("Posisi SOL/USDC doang", x => pct(x.quoteOnly, 0)), row("Posisi untung", x => pct(x.posWin, 0)), row("Rugi terbesar", x => spct(x.worstPct)), row("PnL per modal", x => spct(x.roi))], "Konsisten lawan rugi")}<p class="pa-note">Angka tengah per kelompok, semua periode. ${GOOD}</p></div>
      ${d.cuts.map(c => `<div class="pa-sec"><h3>${esc(c.name)}</h3>${table(["", "Hasil per wallet", "Posisi untung", "10% terburuk", "Posisi"], c.rows.map(r => `<tr class="${r.enough ? "" : "dp-thin"}"><td>${esc(r.label)}${r.best ? ' <span class="dp-lv OPEN">Tertinggi</span>' : ""}</td>${cell("Hasil per wallet", r.enough ? (r.roi > 0 ? "+" : "") + pct(r.roi, 2) : "data kurang", r.enough ? (r.roi > 0 ? "pos" : r.roi < 0 ? "neg" : "") : "muted")}${cell("Posisi untung", pct(r.win, 0))}${cell("10% terburuk", ok(r.bad10) ? spct(r.bad10) : "--")}${cell("Posisi", num(r.n))}</tr>`), c.name)}</div>`).join("")}
      <p class="pa-note">Hasil per wallet: PnL dibagi modal, diambil angka tengah dari wallet yang punya minimal 3 posisi di kelompok itu. Butuh 20 wallet biar dianggap cukup. 10% terburuk: satu dari sepuluh posisi hasilnya segini atau lebih jelek.</p>`;
  }

  // ---------------------------------------------------------------- one wallet
  function wOne(d) {
    const p = d.profile || {}, live = d.open || [];
    const fact = (k, v, c = "") => `<span><small>${k}</small><b class="${c}">${v}</b></span>`;
    const openLine = r => `<tr><td><button class="dp-coin" data-pool="${esc(r.pool)}">${esc(r.symbol)}</button></td>${cell("Modal", usd(r.depositUsd))}${cell("PnL", `${signed(r.pnlUsd)} <small>${ok(r.pnlPct) ? spct(r.pnlPct) : ""}</small>`, tone(r.pnlUsd))}${cell("Range dari harga", ok(r.loPct) ? `${spct(r.loPct)} … ${spct(r.hiPct)}` : "--")}${cell("Slice", num(r.slices))}
      <td data-l="Status"><span class="${r.inRange ? "pos" : "warn"}">${r.inRange ? "Dalam range" : "Di luar range"}</span></td><td data-l="Tiru">${copy(r, p.hold)}</td></tr>`;
    const oldLine = r => `<tr><td><button class="dp-coin" data-pool="${esc(r.pool)}">${esc(r.symbol)}</button></td>${cell("Tutup", when(r.closedAt))}${cell("Tahan", mins(r.hold))}${cell("Modal", usd(r.depositUsd))}${cell("Range", pct(r.depth, 0))}${cell("Slice", num(r.slices))}${cell("Isi", way(r.quoteShare))}${cell("Umur pool", hours(r.poolAge))}${cell("PnL", `${signed(r.pnlUsd)} <small>${spct(r.pnlPct)}</small>`, tone(r.pnlUsd))}</tr>`;
    return `<div class="pa-head"><button class="btn" data-wback>← Kembali</button><h2>${short(esc(d.wallet))}</h2>${star(d.wallet, d.fav)}${badge(d.profile?.label)}<a href="${esc(d.url)}" target="_blank" rel="noopener">Solscan ↗</a></div>
      <p class="pa-note dp-full">${esc(d.wallet)}</p><p class="pa-note">${d.access == null ? "Status akses web nggak diketahui." : d.access ? "Punya akses resmi ke web DLMM Pro." : "Nggak ada di daftar akses web DLMM Pro."} Terakhir aktif ${when(d.last)}.</p>
      ${d.notes.map(x => `<p class="pa-note warn">${esc(x)}</p>`).join("")}
      ${ok(p.pnl) ? `<div class="dp-facts">${fact("PnL", signed(p.pnl), tone(p.pnl))}${fact("PnL per modal", spct(p.roi), tone(p.roi))}${fact(`Untung dari ${num(p.pools)} pool`, pct(p.win, 0))}${fact("Tanpa pool terbaik", signed(p.exBest), tone(p.exBest))}${fact("Posisi selesai", num(p.positions))}</div>` : ""}
      ${p.sample ? `<div class="pa-sec"><h3>Cara mainnya</h3><div class="dp-facts">${fact("Modal per posisi", usd(p.size))}${fact("Lama tahan", mins(p.hold))}${fact("Dalamnya range", pct(p.depth, 0))}${fact("Slice", num(p.slices))}${fact("Umur pool waktu masuk", hours(p.poolAge))}${fact("SOL/USDC doang", pct(p.quoteOnly, 0))}${fact("Posisi untung", pct(p.posWin, 0))}${fact("Rugi terbesar", `${spct(p.worstPct)}`, p.worstPct < 0 ? "neg" : "")}</div><p class="pa-note">Angka tengah dari ${num(p.sample)} posisi selesai yang disampel.${p.skipped ? ` ${p.skipped} pool nggak dihitung karena harganya ngaco.` : ""}</p></div>` : `<div class="pa-state"><p>Belum ada posisi selesai yang bisa dianalisis.</p></div>`}
      <div class="pa-sec"><h3>Lagi dibuka</h3>${live.length ? table(["Koin", "Modal", "PnL", "Range dari harga", "Slice", "Status", "Tiru"], live.map(openLine), "Posisi terbuka wallet ini") + (d.openMore ? '<p class="pa-note">Cuma 10 pool pertama yang dibaca.</p>' : "") : `<p class="pa-note">${d.open ? "Nggak ada posisi terbuka sekarang." : "Posisi terbuka belum kebaca."}</p>`}</div>
      ${d.recent.length ? `<div class="pa-sec"><h3>Posisi selesai terakhir</h3>${table(["Koin", "Tutup", "Tahan", "Modal", "Range", "Slice", "Isi", "Umur pool", "PnL"], d.recent.map(oldLine), "Riwayat posisi")}<p class="pa-note">Dari sampel yang dianalisis, jadi nggak semua posisi ada di sini.</p></div>` : ""}`;
  }

  // ---------------------------------------------------------------- wiring
  const key = () => wallet ? "wOne" : view;
  const reset = () => { wallet = null; note = ""; };
  const urls = {
    wList: () => "wallets?" + new URLSearchParams({ sort, group, n, ...(q ? { q } : {}) }), wLive: () => "wallets/live", wStats: () => "wallets/stats?days=" + days,
    wOne: f => "wallet?" + new URLSearchParams({ wallet, ...(f ? { force: 1 } : {}) })
  };
  function change(e) {
    if (e.target.id === "dpwGroup") { group = e.target.value; n = 50; } else if (e.target.id === "dpwSort") sort = e.target.value; else return false;
    e.target.blur(); ctx.reload(); return true;
  }
  function submit(e) {
    if (e.target.id !== "dpwFind") return;
    const box = e.target.querySelector("#dpwQ"), v = box.value.trim();
    // Longer than an address could be a private key: drop it before it is stored, sent or drawn.
    if (v && !/^[1-9A-HJ-NP-Za-km-z]{1,44}$/.test(v)) { box.value = ""; q = ""; note = "Itu bukan alamat wallet Solana, jadi gue kosongin lagi. Jangan pernah tempel private key di sini."; e.target.nextElementSibling.textContent = note; return; }
    note = ""; q = v; n = 50; box.blur(); ctx.reload();
  }
  function click(b) {
    const s = b.dataset;
    if (s.wv) { view = s.wv; ctx.reload(); }
    else if (s.wallet) { wallet = s.wallet; ctx.fresh("wOne"); }
    else if ("wback" in s) { wallet = null; ctx.reload(); }
    else if ("more" in s) { n += 100; ctx.reload(); }
    else if (s.days) { days = +s.days; ctx.fresh("wStats"); }
    else if (s.copy) ctx.paper(s.copy, { name: "Tiru wallet", usd: 200, top: 0, bottom: Math.min(95, Math.max(1, Math.round(+s.depth))), slices: Math.min(10, Math.max(1, Math.round(+s.slices))), holdMinutes: s.hold ? Math.min(10080, Math.max(10, Math.round(+s.hold / 5) * 5)) : 60, stopLossPct: 10,
      note: "Range dan slice dari posisi wallet itu, dipasang dari harga sekarang. Modal dan stop loss dari gue, silakan ubah. Slice maksimal 10 dan tahan minimal 10 menit." });
    else if (s.fav) {
      const on = b.getAttribute("aria-pressed") !== "true", mark = v => { b.classList.toggle("on", v); b.setAttribute("aria-pressed", v); b.textContent = v ? "★" : "☆"; };
      mark(on);
      post("wallets/fav", { wallet: s.fav, on }).then(d => { if (!d.ok) throw 0; ctx.load(); }).catch(() => mark(!on));
    } else return false;
    return true;
  }
  return { key, reset, urls, change, submit, click, views: { wList, wLive, wStats, wOne }, names: { wList: "daftar wallet", wLive: "posisi terbuka", wStats: "analitik", wOne: "wallet ini" } };
};

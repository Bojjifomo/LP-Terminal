/* Catatan: what was really earned, after gas and swaps, and the owner's total limits (core/cashbook.py, core/limits.py). */
window.NetJournal = (function () {
  const NAME = { elysium: "Elysium", rh: "Robinhood", solana: "Solana", bnb: "BNB", ink: "Ink", xlayer: "X Layer" };
  const ACT = { open: "buka", "tight-open": "buka tight", close: "tutup", closeswap: "tutup + jual", claim: "ambil fee", reenter: "re-entry", flip: "flip", swap: "swap", cleanup: "cleanup" };
  let box = null, days = 30, data = null, seq = 0;
  const usd = v => v == null ? "—" : `${v < 0 ? "-" : ""}$${Math.abs(v).toLocaleString("id-ID", { minimumFractionDigits: 2, maximumFractionDigits: 2 })}`;
  const sign = v => `<b class="${v > 0 ? "pos" : v < 0 ? "neg" : ""}">${v > 0 ? "+" : ""}${usd(v)}</b>`;
  const pct = v => v == null ? "—" : `${v > 0 ? "+" : ""}${v.toLocaleString("id-ID", { maximumFractionDigits: 2 })}%`;
  const day = t => new Date(t * 1000).toLocaleString("id-ID", { day: "numeric", month: "short", hour: "2-digit", minute: "2-digit" });

  async function load() {
    const mine = ++seq;
    let got;
    try { got = await getJson(`/api/net?days=${days}`, null, 20000); } catch (e) { got = { failed: e.message }; }
    if (mine !== seq) return;
    data = got;
    paint();
  }
  function table(rows, name) {
    return `<ul class="nj-list">${rows.map(r => `<li><div class="nj-row"><span><b>${esc(name(r.key))}</b><span class="nj-sub">${r.n} posisi, ${r.wins} untung · fee ${pct(r.feeDayPct)} per hari dari modal</span></span>
      <span>${sign(r.netUsd)}<span class="nj-sub">${pct(r.netDayPct)} per hari</span></span></div></li>`).join("")}</ul>`;
  }
  function journey(j) {
    const flags = [j.outside && "ditutup di luar aplikasi", !j.exact && "sebagian perkiraan", j.waiting && "transaksinya masih dibaca", j.leftUsd > 0.01 && `termasuk ${usd(j.leftUsd)} token belum dijual`].filter(Boolean);
    return `<li><details><summary><div class="nj-row"><span><b>${esc(j.symbol || "?")}</b> ${NAME[j.chain] || ""}<span class="nj-sub">${day(j.closedAt)} · ${esc(j.strategy)}${j.steps.length > 2 ? ` · ${j.steps.length} langkah` : ""}</span></span>
      <span>${j.noBasis ? "modal awal nggak ketahuan" : sign(j.netUsd)}<span class="nj-sub">${j.auto ? "auto" : "manual"}</span></span></div></summary>
      <p>Modal ${usd(j.inUsd)} · fee ${usd(j.feesUsd)} · gas ${usd(j.gasUsd)}${j.ilUsd != null ? ` · IL ${usd(j.ilUsd)}` : ""}${flags.length ? `<br>${esc(flags.join(", "))}` : ""}</p>
      <ul class="nj-list">${j.steps.map(s => `<li class="nj-row"><span>${ACT[s.action] || esc(s.action)}${s.outside ? " di luar" : ""}<span class="nj-sub">${day(s.ts)}</span></span><span>${s.usd > 0 ? "+" : ""}${usd(s.usd)}</span></li>`).join("")}</ul></details></li>`;
  }
  function paint() {
    if (!box) return;
    const keep = document.activeElement?.closest?.(".nj-limits") && data && !data.failed;
    if (keep) return;                                       // never redraw the form while it is being filled in
    if (!data) { box.innerHTML = `<div class="nj"><p aria-busy="true">Baca catatan…</p></div>`; return; }
    if (data.failed) { box.innerHTML = `<div class="nj"><p class="warn">Catatan belum kebaca: ${esc(data.failed)}</p><button class="btn" data-nj="again">Coba lagi</button></div>`; return; }
    const t = data.total, L = data.limits || {};
    box.innerHTML = `<div class="nj"><div class="nj-days" role="group" aria-label="Rentang">${[7, 30, 0].map(d => `<button class="btn ${d === days ? "on" : ""}" aria-pressed="${d === days}" data-days="${d}">${d ? d + " hari" : "Semua"}</button>`).join("")}</div>
      ${data.n ? `<div class="nj-big">${sign(t.netUsd)}</div><p>Untung bersih dari ${data.n} posisi yang udah ditutup, ${data.wins} untung. Dihitung dari uang yang beneran keluar dan masuk wallet.</p>
        <div class="nj-parts"><div><small>Fee</small>${sign(t.feesUsd)}</div><div><small>IL</small>${sign(t.ilUsd)}</div><div><small>Gas</small>${sign(-t.gasUsd)}</div><div><small>Swap dan harga token</small>${sign(t.restUsd)}</div></div>
        <h2>Strategi, dari hasil per hari terbaik</h2>${table(data.strategies, k => k)}
        <h2>Pool, dari hasil per hari terbaik</h2>${table(data.pools.slice(0, 12), k => { const [c, s] = k.split("|"); return `${s} · ${NAME[c] || c}`; })}`
      : `<p>Belum ada posisi yang ditutup di rentang ini. Catatan bersih jalan mulai versi ini, jadi posisi lama ada di Review.</p>`}
      ${data.waiting ? `<p>${data.waiting} posisi masih dibaca dari chain, belum dihitung.</p>` : ""}
      ${data.journeys.length ? `<h2>Perjalanan posisi</h2><ul class="nj-list">${data.journeys.map(journey).join("")}</ul>` : ""}
      <h2>Batas total</h2><p>Berlaku buat semua chain, termasuk re-entry dan flip otomatis. Nutup posisi nggak pernah ditahan. Kosong atau 0 artinya mati. Hasil hari ini ${usd(data.today)}.</p>
      <div class="nj-limits"><label>Modal maksimal di semua posisi ($)<input id="njCap" inputmode="decimal" value="${L.maxDeployedUsd || ""}"></label>
        <label>Rugi maksimal sehari ($)<input id="njLoss" inputmode="decimal" value="${L.maxLossDayUsd || ""}"></label>
        <button class="btn go" data-nj="save">Simpan batas</button></div><p id="njMsg" role="status"></p></div>`;
  }
  document.addEventListener("click", async e => {
    const b = e.target.closest("#notesMain [data-days], #notesMain [data-nj]");
    if (!b) return;
    if (b.dataset.days) { days = +b.dataset.days; return load(); }
    if (b.dataset.nj === "again") return load();
    const num = id => document.getElementById(id).value.trim().replace(",", ".") || "0";
    try {
      const r = await trade.call("/api/limits", { maxDeployedUsd: num("njCap"), maxLossDayUsd: num("njLoss") });
      if (!r.ok) throw Error(r.error);
      data.limits = r.limits;
      document.getElementById("njMsg").textContent = "Tersimpan.";
    } catch (err) { document.getElementById("njMsg").textContent = err.message; }
  });
  return { show(el) { box = el; if (!el.firstChild) paint(); load(); } };
})();

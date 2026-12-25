/* "Seberapa jauh koin ini biasanya turun" inside the open-LP form. Numbers come from core/range_bench.py
   (this pool's own hourly candles). Picking a range only fills the form; opening stays a normal click. */
window.RangeBench = (function () {
  let row = null, chain = null, pick = null, cur = null, data = null, seq = 0, timer = null, tries = 0, own = null, want = null;
  const box = () => document.querySelector("#zBench");
  const one = v => Number(v).toLocaleString("id-ID", { maximumFractionDigits: 1 });
  const STATE = { TENANG: ["Lagi tenang", "pos"], NORMAL: ["Normal", ""], LIAR: ["Lagi liar", "warn"] };

  function mount(r, onPick) {
    row = r; chain = chainId(); pick = onPick; cur = data = own = want = null; tries = 0; seq++;
    clearTimeout(timer);
    box().innerHTML = `<div class="rb-head"><b>Range dari data harga koin ini</b></div><div id="rbBody" aria-live="polite"><div class="pa-skel"></div><p class="pa-note">Baca riwayat harga…</p></div><p class="rb-loss" id="rbLoss"></p>`;
  }
  // The number typed by hand. A pick never replaces it on one tap: it asks first.
  function typed(v) { own = v > 0 ? v : null; want = null; }
  function ask(next, ms = 250) { cur = next; clearTimeout(timer); timer = setTimeout(load, ms); }

  async function load() {
    const el = box(), n = ++seq;
    if (!el || !cur) return;
    const keys = ["pool", "token", "symbol", "quoteSymbol", "quoteUsd", "solUsd", "priceUsd", "lpFeePct", "tvlUsd", "tickSpacing", "binStep"];
    const q = new URLSearchParams(keys.filter(k => row[k] != null).map(k => [k, row[k]]));
    for (const k of ["top", "bottom", "slices"]) q.set(k, cur[k]);
    let d;
    try { d = await getJson("/api/range-bench?" + q, null, 15000); }
    catch (e) { d = { ok: false, status: "error", error: "Data harga gagal diambil." }; }
    if (n !== seq || el !== box() || chain !== chainId()) return;
    data = d;
    paint();
    const wait = d.ok ? 0 : d.status === "loading" ? 3 : d.status === "rate_limited" ? Math.max(15, d.retryIn || 60) : 0;
    if (wait && ++tries < 12) timer = setTimeout(load, wait * 1000);
  }

  function paint() {
    const body = document.querySelector("#rbBody"), loss = document.querySelector("#rbLoss"), d = data;
    loss.innerHTML = d.lossPct == null ? "" : `Kalau harga sampai −${one(cur.bottom)}%: rugi sekitar <b class="neg">${fmtUsd(cur.sz * d.lossPct / 100)}</b> (${one(d.lossPct)}%), belum dikurangi fee yang lu dapet.`;
    if (!d.ok) {
      const loading = d.status === "loading" && tries < 11;
      body.innerHTML = loading ? `<div class="pa-skel"></div><p class="pa-note">Baca riwayat harga…</p>`
        : `<p class="pa-note">${esc(d.error || "Data harga belum bisa diambil.")}${d.status === "rate_limited" && tries < 11 ? " Dicoba lagi otomatis." : ""}</p><button type="button" class="btn" id="rbRetry">Coba lagi</button>`;
      const b = document.querySelector("#rbRetry");
      if (b) b.onclick = () => { tries = 0; b.disabled = true; load(); };
      return;
    }
    const [label, tone] = STATE[d.state] || STATE.NORMAL, days = Math.round(d.days);
    const versus = d.volRatio >= 1.1 || d.volRatio <= .9 ? `geraknya ${one(d.volRatio)}x dari biasanya` : "geraknya kayak biasa";
    body.innerHTML = `<p class="rb-state"><b class="${tone}">${label}</b>: ${versus}, dibanding ${days} hari terakhir koin ini sendiri.${d.peers ? ` Naik/turun 24 jam ${one(d.peers.mine)}%, median ${d.peers.n} pool di chain ini ${one(d.peers.median)}%.` : ""}</p>
      <div class="rb-picks" role="group" aria-label="Pilih batas bawah range">${d.ranges.map(x => { const on = Math.abs(x.bottom - cur.bottom) < .05; return `<button type="button" class="rb-pick" data-bottom="${x.bottom}" aria-pressed="${on}"><span>${esc(x.label)}</span><b>−${one(x.bottom)}%</b><small>tahan ${x.stay} dari 100 hari</small></button>`; }).join("")}</div>
      ${want != null ? `<p class="rb-state warn" role="alert">Ganti range lu dari −${one(own)}% jadi <b>−${one(want)}%</b>?</p><div class="rb-ask"><button type="button" class="btn" id="rbKeep">Tetap −${one(own)}%</button><button type="button" class="btn" id="rbSwap">Ganti jadi −${one(want)}%</button></div>` : ""}
      ${d.yours ? `<p class="rb-state">Range lu −${one(d.yours.bottom)}%: tahan sekitar <b>${d.yours.stay} dari 100 hari</b>. Penurunan 24 jam terparah: −${one(d.worst)}%.</p>` : ""}
      ${d.thin ? `<p class="warn">Data baru ${days} hari, jadi angkanya masih kasar.</p>` : ""}
      <details><summary>Dari mana angkanya?</summary><p class="pa-note">"Tahan" artinya harga nggak nembus batas bawah dalam 24 jam. Dihitung dari candle 1 jam pool ini (GeckoTerminal), disesuaikan sama gerak 24 jam terakhir. Dites ke ${d.check.tests.toLocaleString("id-ID")} hari di ${d.check.pools} pool: target 50 / 80 / 95 kejadiannya ${["50", "80", "95"].map(k => one(d.check.held[k])).join(" / ")}. Koin yang keburu mati jarang masuk tes, jadi ini nggak nangkep risiko rug.</p></details>`;
    const take = v => { own = want = null; pick(v); };
    if (want != null) {
      document.querySelector("#rbKeep").onclick = () => { want = null; paint(); };
      document.querySelector("#rbSwap").onclick = () => take(want);
    }
    body.querySelectorAll("[data-bottom]").forEach(b => b.onclick = () => {
      const v = +b.dataset.bottom;
      if (own == null || Math.abs(own - v) < .05) return take(v);
      want = v; paint(); document.querySelector("#rbKeep").focus();
    });
  }
  return { mount, ask, typed };
})();

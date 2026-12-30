/* Alert pool: pools whose fee stays high, from every chain, and the owner's limits for them (core/pool_alerts.py). */
window.PoolAlerts = (function () {
  const NAME = { elysium: "Elysium", rh: "Robinhood", solana: "Solana", bnb: "BNB", ink: "Ink", xlayer: "X Layer" };
  const SEEN = "lpterm.alertSeen", THEN = "lpterm.alertPool";
  const el = id => document.getElementById(id);
  let data = null, told = null;
  const kept = () => { try { return +(localStorage.getItem(SEEN) || 0); } catch (e) { return 0; } };
  const keep = n => { try { localStorage.setItem(SEEN, String(n)); } catch (e) {} };
  const pct = v => `${Number(v).toLocaleString("id-ID", { maximumFractionDigits: 1 })}%`;
  const ago = t => { const m = Math.max(0, Math.round(Date.now() / 60000 - t / 60)); return m < 1 ? "baru aja" : m < 60 ? `${m} menit lalu` : m < 1440 ? `${Math.round(m / 60)} jam lalu` : `${Math.round(m / 1440)} hari lalu`; };

  function badge() {
    const n = data ? data.items.filter(x => x.id > kept()).length : 0;
    document.querySelectorAll("[data-alertcount]").forEach(b => { b.textContent = n || ""; b.classList.toggle("hidden", !n); });
  }
  async function poll() {
    try { data = await getJson("/api/pool-alerts"); } catch (e) { return; }
    const fresh = told == null ? [] : data.items.filter(x => x.id > told);
    told = data.last;
    if (fresh.length) {
      const x = fresh[0], more = fresh.length > 1 ? `, dan ${fresh.length - 1} lagi` : "";
      toast(`Fee tinggi: ${x.symbol} di ${NAME[x.chain]}, ${pct(x.fee24h)} per hari${more}`);
      notify("Pool fee tinggi", `${x.symbol} di ${NAME[x.chain]}, ${pct(x.fee24h)} per hari${more}`);
    }
    badge();
  }
  function row(x, seen) {
    return `<li><button class="pal-row" data-pal="${esc(x.pool)}" data-c="${esc(x.chain)}"><span><b>${esc(x.symbol)}</b> ${NAME[x.chain] || esc(x.chain)}${x.id > seen ? ` <em>baru</em>` : ""}
      <small>${ago(x.t)}${x.again ? ", naik lagi" : ""} · TVL ${fmtUsd(x.tvlUsd)}${x.level === "CAREFUL" ? " · ada catatan risiko" : x.level === "OPEN" ? "" : " · belum lolos cek"}</small></span>
      <span><b class="pos">${pct(x.fee24h)}</b><small>1 jam: ${pct(x.fee1h)}</small></span></button></li>`;
  }
  function paint(seen) {
    const c = data.config, tick = (id, on, name) => `<label class="pal-tick"><input type="checkbox" id="${id}" ${on ? "checked" : ""}> ${name}</label>`;
    el("modalCard").innerHTML = `<div class="pal"><h3>Alert pool</h3>
      <p>Pool yang fee-nya tinggi di 1 jam terakhir dan juga di 24 jam. Cuma ngabarin, nggak pernah buka posisi sendiri. Angkanya fee per hari dibagi TVL, belum dipotong IL.</p>
      ${data.items.length ? `<ul class="pal-list">${data.items.map(x => row(x, seen)).join("")}</ul>`
        : `<p class="pal-none">${c.enabled ? "Belum ada pool yang lewat batas lo. Semua chain dicek tiap beberapa menit." : "Alert lagi mati."}</p>`}
      <h4>Atur</h4>
      ${tick("palOn", c.enabled, "Alert nyala")}
      ${tick("palPhone", c.phone, "Kirim juga ke HP")}
      ${c.phone && !data.phone.length ? `<p class="warn">HP belum nyambung. Isi TELEGRAM_BOT_TOKEN dan TELEGRAM_CHAT_ID, atau NTFY_TOPIC, di .env.</p>` : ""}
      ${tick("palGate", c.requireGates, "Cuma pool yang lolos cek risiko")}
      <div class="pal-nums"><label>Fee minimal per hari (%)<input id="palFee" inputmode="decimal" value="${c.minFeePctDay}"></label>
        <label>TVL minimal ($)<input id="palTvl" inputmode="decimal" value="${c.minTvlUsd}"></label>
        <label>Kabarin lagi kalau fee naik (kali)<input id="palAgain" inputmode="decimal" value="${c.againX}"></label></div>
      <fieldset><legend>Chain</legend>${Object.keys(NAME).map(k => tick("palC_" + k, c.chains.includes(k), NAME[k])).join("")}</fieldset>
      <p id="palMsg" role="status"></p>
      <div class="acts"><button class="btn go" id="palSave">Simpan</button><button class="btn" id="palClose">Tutup</button></div></div>`;
    el("palClose").onclick = closeModal;
    el("palSave").onclick = save;
  }
  async function save() {
    const num = id => el(id).value.trim().replace(",", ".");
    const msg = el("palMsg");
    try {
      const r = await trade.call("/api/pool-alerts", { enabled: el("palOn").checked, phone: el("palPhone").checked, requireGates: el("palGate").checked,
        minFeePctDay: num("palFee"), minTvlUsd: num("palTvl"), againX: num("palAgain"), chains: Object.keys(NAME).filter(k => el("palC_" + k).checked) });
      if (!r.ok) throw Error(r.error);
      data = r;
      paint(kept());
      el("palMsg").textContent = "Tersimpan. Berlaku mulai pengecekan berikutnya.";
    } catch (e) { msg.textContent = e.message; msg.className = "warn"; }
  }
  async function open() {
    el("modalCard").classList.remove("wide");
    el("modalCard").innerHTML = `<div class="pal"><h3>Alert pool</h3><p aria-busy="true">Baca alert…</p></div>`;
    el("modal").classList.remove("hidden");
    try { data = await getJson("/api/pool-alerts"); } catch (e) {
      el("modalCard").innerHTML = `<div class="pal"><h3>Alert pool</h3><p class="warn">Belum kebaca: ${esc(e.message)}</p><div class="acts"><button class="btn" onclick="closeModal()">Tutup</button></div></div>`;
      return;
    }
    const seen = kept();
    paint(seen);
    told = data.last;
    keep(data.last);
    badge();
  }
  // The pool itself, on its own chain. Another chain needs a reload; the tap waits for that, a minute at most.
  async function go(c, pool) {
    if (c !== chainId()) {
      try { localStorage.setItem(THEN, JSON.stringify({ c, pool, at: Date.now() })); } catch (e) {}
      return window.__lpSwitchChain(c);
    }
    closeModal();
    setView("pools");
    for (let i = 0; i < 40 && !state.data; i++) await new Promise(r => setTimeout(r, 500));
    const r = state.data && findRow(pool);
    if (r) return renderDetail(r);
    el("q").value = pool;
    runSearch(pool);
  }
  function start() {
    let t = null;
    try { t = JSON.parse(localStorage.getItem(THEN) || "null"); localStorage.removeItem(THEN); } catch (e) {}
    if (t && t.c === chainId() && Date.now() - t.at < 60000) go(t.c, t.pool);
    poll();
    setInterval(() => { if (!document.hidden) poll(); }, 60000);
  }
  document.addEventListener("click", e => {
    const b = e.target.closest("[data-pal]");
    if (b) return go(b.dataset.c, b.dataset.pal);
    if (e.target.closest("[data-openalerts]")) open();
  });
  return { start, open };
})();

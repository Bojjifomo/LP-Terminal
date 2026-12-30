/* 📊 Review: where the closed positions come from, and the list of them (core/closed_history.py). */
window.ReviewSource = (function () {
  const NAME = { elysium: "Elysium", rh: "Robinhood", solana: "Solana", bnb: "BNB", ink: "Ink", xlayer: "X Layer" };
  const HOW = { close: "tutup", closeswap: "tutup + jual" };
  const day = t => new Date(t * 1000).toLocaleString("id-ID", { day: "numeric", month: "short", hour: "2-digit", minute: "2-digit" });
  const date = t => new Date(t * 1000).toLocaleDateString("id-ID", { day: "numeric", month: "short", year: "numeric" });
  const held = h => h == null ? "" : h < 1 ? ` · ${Math.max(1, Math.round(h * 60))} menit` : h < 48 ? ` · ${h.toFixed(1)} jam` : ` · ${Math.round(h / 24)} hari`;
  let timer = null;

  function line(s) {
    const n = NAME[s.chain] || s.chain, bits = [];
    if (s.kind === "chain") {
      bits.push(`${n}: semua trade wallet lu${s.since ? ` sejak ${date(s.since)}` : ""}, dibaca langsung dari chain. Tiap re-entry dihitung satu trade.`);
      if (s.chain === "solana") bits.push("Angkanya dari Meteora, jadi belum termasuk slippage waktu jual tokennya.");
      if (s.skipped) bits.push(`${s.skipped} transaksi nggak bisa dihitung.`);
    } else {
      const from = s.booksSince ? `Re-entry, flip, dan penutupan dari app lain ikut dihitung sejak ${date(s.booksSince)}` : "Re-entry, flip, dan penutupan dari app lain ikut dihitung mulai versi ini";
      bits.push(`${n}: dari catatan terminal. ${from}; yang sebelumnya cuma Close biasa. Re-entry dan flip digabung sama posisi awalnya.`);
    }
    if (s.syncing) bits.push(s.kind === "chain" ? "Lagi ngecek trade baru…" : "Lagi baca riwayat lengkap dari chain, pertama kali bisa beberapa menit (Robinhood dan Elysium paling lama). Angka di sini masih sementara.");
    else if (s.error) bits.push(`Update terakhir gagal (${s.error}).`);
    return `<p class="${s.error || s.syncing && s.kind !== "chain" ? "warn" : "muted"}" role="status">${esc(bits.join(" "))}</p>`;
  }
  const notes = r => (r.sources || []).map(line).join("");

  function trades(r) {
    const rows = (r.recent || []).filter(x => x.pnlUsd != null || x.pnlPct != null);
    if (!rows.length) return "";
    return `<h4>Trade terakhir</h4><table class="rtable"><tr><th>koin</th><th class="r">modal</th><th class="r">PnL</th><th class="r">%</th></tr>
      ${rows.map(x => `<tr><td>${esc(x.symbol || "?")}<br><small class="muted">${esc(day(x.ts))}${HOW[x.how] ? " · " + HOW[x.how] : ""}${held(x.heldHours)}</small></td>
        <td class="r">${x.depositUsd ? mU(x.depositUsd) : "--"}</td><td class="r">${x.pnlUsd == null ? "--" : `<span class="${x.even ? "muted" : cls(x.pnlUsd)}">${x.pnlUsd > 0 ? "+" : ""}${mU(x.pnlUsd)}</span>`}</td>
        <td class="r">${x.even ? "impas" : x.pnlPct == null ? "--" : fmtPct(x.pnlPct, 2, true)}</td></tr>`).join("")}</table>`;
  }

  /* Draw again once the background read is done, if Review is still open. */
  function follow(r, days, again) {
    clearTimeout(timer);
    if (!(r.sources || []).some(s => s.syncing)) return;
    const open = () => document.getElementById("rRiskBtn") && !document.getElementById("modal").classList.contains("hidden");
    timer = setTimeout(async function look() {
      if (!open()) return;
      let now;
      try { now = await getJson(`/api/review?days=${days || 0}`); } catch (e) { now = r; }
      if (!open()) return;
      if ((now.sources || []).some(s => s.syncing)) timer = setTimeout(look, 4000);
      else again(days);
    }, 3000);
  }
  return { notes, trades, follow };
})();

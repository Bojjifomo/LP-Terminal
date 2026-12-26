/* "Baru ditutup" above the positions: what closed in the last day, when, and which rule or button did it.
   Data comes with the portfolio (core/last_closes.py). Nothing here can trade. */
window.ClosedNote = (function () {
  const signed = v => `${v < 0 ? "−" : "+"}${Math.abs(v).toLocaleString("id-ID", { maximumFractionDigits: 2 })}%`;
  const when = ts => new Date(ts * 1000).toLocaleString("id-ID", { day: "numeric", month: "short", hour: "2-digit", minute: "2-digit" });
  const why = r => r.auto ? `ditutup otomatis: ${r.why || "alasannya ada di ⚙ Auto → Log"}` : `ditutup dari tombol ${r.how === "close" ? "Close" : "Close + swap"}`;

  function paint(pf) {
    const el = document.querySelector("#pfClosed"), rows = pf.closed || [];
    if (!el) return;
    el.classList.toggle("hidden", !rows.length);
    el.innerHTML = rows.length ? `<b>Baru ditutup</b><ul>${rows.map(r => `<li><b>${esc(r.symbol)}</b> ${esc(when(r.ts))} · ${esc(why(r))}${r.pnlPct != null ? ` · PnL sebelum ditutup <b class="${r.pnlPct < 0 ? "neg" : "pos"}">${signed(r.pnlPct)}</b>` : ""}</li>`).join("")}</ul>` : "";
  }
  return { paint };
})();

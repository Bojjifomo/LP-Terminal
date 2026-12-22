/* Edge Lab view. Real journal and paper races are two requests to two sources and never share a table. */
window.EdgeLab = (function () {
  let box = null, src = "real", strat = "you", sample = false, seq = 0;
  const NAME = { you: "Setup lu", s1: "1-Slice TA", s2: "2-Slice TA", s3: "3-Slice TA", s4: "4-Slice TA", s5: "5-Slice TA" };
  const pct = (v, d = 2) => v == null || !isFinite(v) ? "--" : (v > 0 ? "+" : v < 0 ? "−" : "") + Math.abs(v).toFixed(d) + "%";
  const tone = v => v > 0 ? "pos" : v < 0 ? "neg" : "";
  const VERDICT = { "EDGE BERTAHAN": "Edge bertahan walau koin terbaik dibuang.", "TERGANTUNG SATU KOIN": "Untungnya datang dari satu koin. Tanpa koin itu, minus.", "EKSPEKTASI NEGATIF": "Ekspektasi negatif: rata-rata trade rugi." };
  const rule = r => [r.stop == null ? "" : `stop −${r.stop}%`, r.hold == null ? "" : `max ${r.hold} jam`].filter(Boolean).join(", ") || "tanpa aturan";

  function show(el) { box = el; box.onclick = click; load(); }
  async function load() {
    const n = ++seq;
    box.innerHTML = head() + `<div aria-busy="true" class="pa-sec"><p class="pa-note" role="status">Menghitung…</p><div class="pa-skel"></div><div class="pa-skel"></div></div>`;
    try {
      const d = await getJson(`/api/edge-lab?source=${src}&strategy=${strat}${sample ? "&sample=1" : ""}`, null, 20000);
      if (n !== seq) return;
      if (!d.ok || d.source !== src) throw Error(d.error || "Jawaban Edge Lab nggak lengkap.");
      box.innerHTML = head() + body(d);
    } catch (e) { if (n === seq) box.innerHTML = head() + `<div class="pa-state err" role="alert"><p>Edge Lab gagal dimuat: ${esc(e.message || e)}</p><button class="btn" data-e="retry">Coba lagi</button></div>`; }
    const s = box.querySelector("#elStrat"); if (s) s.onchange = () => { strat = s.value; load(); };
  }
  function head() {
    return `<div class="pa-head"><h2>Apakah edge-nya nyata?</h2><span class="pa-src ${src === "real" ? "real" : "paper"}">${src === "real" ? "REAL JOURNAL" : "PAPER ARENA"}</span>${sample ? '<span class="pa-src sample">SAMPLE</span>' : ""}<span class="spacer"></span>
      <div class="seg" role="group" aria-label="Sumber data"><button data-src="real" class="${src === "real" ? "on" : ""}" aria-pressed="${src === "real"}">Real journal</button><button data-src="paper" class="${src === "paper" ? "on" : ""}" aria-pressed="${src === "paper"}">Paper arena</button></div>
      ${src === "paper" && !sample ? `<select id="elStrat" aria-label="Strategi">${Object.entries(NAME).map(([k, v]) => `<option value="${k}" ${k === strat ? "selected" : ""}>${v}</option>`).join("")}</select>` : ""}${sample ? '<button class="btn" data-e="sample">Tutup contoh</button>' : ""}</div>`;
  }
  function body(d) {
    const miss = d.missingPnl ? `<p class="pa-note">${d.missingPnl} trade nggak dihitung karena jurnalnya nggak nyimpen PnL.</p>` : "";
    if (!d.base.n) return `<div class="pa-state"><p>${src === "real" ? "Belum ada close real dengan PnL di jurnal. Close berikutnya otomatis kecatat." : "Belum ada race paper yang selesai buat strategi ini."}</p><button class="btn" data-e="sample">Lihat contoh tampilan</button></div>${miss}`;
    const say = sample ? "SAMPLE: angka contoh dari candle buatan." : d.enough ? VERDICT[d.verdict] : `Belum cukup data: ${d.tokens}/${d.minTokens} koin, ${d.base.n}/${d.minTrades} trade.`;
    const h = d.replay.heldOut, grid = [...d.replay.grid].sort((a, b) => b.expPct - a.expPct).slice(0, 5), base = d.replay.grid[0];
    return `<p class="pa-answer">${esc(say)}</p>
      <div class="ps-ev"><div><small>Ekspektasi per trade</small><b class="${tone(d.base.expPct)}">${pct(d.base.expPct)}</b></div><div><small>Tanpa koin terbaik</small><b class="${tone(d.worstWithoutPct)}">${pct(d.worstWithoutPct)}</b></div><div><small>Win rate</small><b>${d.base.winPct.toFixed(0)}%</b></div><div><small>Trade / koin</small><b>${d.base.n} / ${d.tokens}</b></div></div>
      ${src === "real" ? `<p class="pa-note">PnL dari jurnal adalah nilai posisi terakhir sebelum close (mark-to-market), belum termasuk gas dan swap saat close. Reenter dan flip nggak masuk jurnal.</p>` : ""}${miss}
      <div class="pa-sec"><h3>Buang satu koin, hitung ulang</h3><table class="pa-table"><thead><tr><th scope="col">Koin</th><th scope="col">Trade</th><th scope="col">Rata-rata koin ini</th><th scope="col">Ekspektasi tanpa koin ini</th></tr></thead><tbody>${d.loto.slice(0, 12).map(r => `<tr><td>${esc(r.symbol)}</td><td class="n" data-l="Trade">${r.n}</td><td class="n" data-l="Koin ini"><span class="${tone(r.tokenExpPct)}">${pct(r.tokenExpPct)}</span></td><td class="n" data-l="Tanpa dia"><span class="${tone(r.expWithoutPct)}">${pct(r.expWithoutPct)}</span></td></tr>`).join("")}</tbody></table>${d.loto.length > 12 ? `<p class="pa-note">12 koin paling berpengaruh dari ${d.loto.length}.</p>` : ""}</div>
      <div class="pa-sec"><h3>Kalau pakai stop loss atau max hold?</h3>${!d.replay.n ? `<p class="pa-note">Belum ada trade dengan rekaman harga. Posisi yang dibuka mulai sekarang direkam tiap 5 menit.</p>` : `
        ${h ? `<p>Diuji di koin yang nggak dipakai buat milih aturan: <b class="pa-num ${tone(h.expPct)}">${pct(h.expPct)}</b> per trade, dibanding <b class="pa-num">${pct(h.baselinePct)}</b> tanpa aturan. Aturan yang paling sering kepilih: ${esc(rule(h.topRule))}.${h.enough ? "" : " Data masih kurang, jangan diikuti dulu."}</p>` : ""}
        <table class="pa-table"><thead><tr><th scope="col">Aturan exit</th><th scope="col">Rata-rata per trade</th><th scope="col">Selisih</th></tr></thead><tbody>${grid.map(r => `<tr><td>${esc(rule(r))}</td><td class="n" data-l="Per trade"><span class="${tone(r.expPct)}">${pct(r.expPct)}</span></td><td class="n" data-l="Selisih">${pct(r.expPct - base.expPct)}</td></tr>`).join("")}</tbody></table>
        <p class="pa-note">5 terbaik dari ${d.replay.grid.length} aturan, ${d.replay.n} trade. Tabel ini dipilih setelah tahu hasilnya, jadi pasti kelihatan lebih bagus dari kenyataan. Angka di atasnya yang jujur.</p>`}</div>`;
  }
  function click(e) {
    const b = e.target.closest("button"); if (!b) return;
    if (b.dataset.src) { src = b.dataset.src; sample = false; load(); }
    else if (b.dataset.e === "sample") { sample = !sample; load(); }
    else if (b.dataset.e === "retry") load();
  }
  return { show };
})();

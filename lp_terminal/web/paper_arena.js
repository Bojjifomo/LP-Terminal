/* Paper Arena view: does any TA strategy beat your own setup? Numbers come from core/paper_arena.py. */
window.PaperArena = (function () {
  const IDS = ["you", "s1", "s2", "s3", "s4", "s5"], SHORT = { you: "Lu", s1: "S1", s2: "S2", s3: "S3", s4: "S4", s5: "S5" };
  let data = null, race = null, sel = null, err = null, sample = false, scope = "closed", tab = "arena", shown = false, timer = null, focus = null, seq = 0, formOpen = false, allClosed = false;
  const root = () => document.querySelector("#viewArena"), at = s => root().querySelector(s);
  const usd = v => v == null || !isFinite(v) ? "--" : (v < 0 ? "−$" : "$") + Math.abs(v).toFixed(Math.abs(v) >= 1000 ? 0 : 2);
  const signed = v => v == null ? "--" : (v > 0 ? "+" : "") + usd(v);
  const pct = (v, d = 1) => v == null || !isFinite(v) ? "--" : (v < 0 ? "−" : "") + Math.abs(v).toFixed(d) + "%";
  const spct = (v, d) => (v > 0 ? "+" : "") + pct(v, d);
  const tone = v => v > 0.004 ? "pos" : v < -0.004 ? "neg" : "";
  const color = id => `var(--s-${id})`, key = id => `<i class="pa-key" style="--c:${color(id)}"></i>`;
  const hours = h => h < 1 ? Math.round(h * 60) + " mnt" : h < 48 ? h.toFixed(1) + " jam" : (h / 24).toFixed(1) + " hari";
  const chainName = { elysium: "Elysium", rh: "RH", solana: "Solana", bnb: "BNB", ink: "Ink", xlayer: "X Layer" };
  const verdict = { UNGGUL: "Unggul", KALAH: "Kalah", BASELINE: "Patokan", "DATA KURANG": "Data kurang", "SATU KOIN": "Cuma 1 koin" };
  const poTag = `<span class="pa-tag po" title="Range nyentuh harga di atas spot. Ladder live cuma bid-side, jadi nggak bisa dibuka lewat Zap.">paper-only</span>`;

  function shell() {
    if (at("#paTabs")) return;
    root().innerHTML = `<div class="pa"><div class="pa-head"><div class="seg" id="paTabs" role="group" aria-label="Arena atau Edge Lab"><button data-t="arena">Paper Arena</button><button data-t="edge">Edge Lab</button></div></div>
      <div id="paMain" class="pa-sec"></div><div id="paEdge" class="pa-sec hidden"></div></div>`;
    root().querySelectorAll("[data-t]").forEach(b => b.onclick = () => { tab = b.dataset.t; tabs(); });
    at("#paMain").addEventListener("click", click);
  }
  function tabs() {
    root().querySelectorAll("[data-t]").forEach(b => { b.classList.toggle("on", b.dataset.t === tab); b.setAttribute("aria-pressed", b.dataset.t === tab); });
    at("#paMain").classList.toggle("hidden", tab !== "arena");
    at("#paEdge").classList.toggle("hidden", tab !== "edge");
    if (tab === "edge") window.EdgeLab?.show(at("#paEdge")); else refresh();
  }
  function show(on) {
    shown = on;
    clearInterval(timer);
    if (!on || !root()) return;
    shell(); tabs();
    // Poll only while someone looks, and never repaint under a form that is being filled in.
    timer = setInterval(() => { if (!document.hidden && tab === "arena" && !sample && !root().querySelector(":is(input,select):focus")) refresh(); }, 30000);
  }

  async function refresh() {
    const n = ++seq;
    if (!data && !err) at("#paMain").innerHTML = `<div aria-busy="true" class="pa-sec"><p class="pa-note" role="status">Memuat arena…</p>${'<div class="pa-skel"></div>'.repeat(4)}</div>`;
    try {
      const d = await getJson("/api/paper-arena" + (sample ? "?sample=1" : ""), null, 15000);
      if (n !== seq) return;
      if (!d.ok || !d.leaderboard) throw Error(d.error || "Jawaban arena nggak lengkap.");
      data = d; err = null;
      const ids = [...d.open, ...d.closed].map(r => r.id);
      if (!ids.includes(sel)) { sel = ids[0] || null; race = null; }
      if (sample) race = d.sampleRace && d.sampleRace.id === sel ? d.sampleRace : null;
      else if (sel) { const got = await getJson("/api/paper-arena/race?id=" + encodeURIComponent(sel), null, 15000); if (n !== seq) return; race = got.ok ? got.race : null; }
    } catch (e) { if (n !== seq) return; err = e.message || String(e); }
    paint();
  }

  function table(rows) {
    return `<table class="pa-table"><thead><tr><th scope="col">Strategi</th><th scope="col">Net PnL kumulatif</th><th scope="col">Delta vs lu</th><th scope="col">Win rate vs lu</th><th scope="col">Fee / IL</th><th scope="col">Gas</th><th scope="col">Swap</th><th scope="col">Rata-rata TIR</th><th scope="col">Max DD</th><th scope="col">Status</th></tr></thead><tbody>${rows.map(r => `<tr class="${r.id === "you" ? "you" : ""}">
      <td><span>${key(r.id)}${esc(r.name)}</span> ${r.openable ? "" : poTag}</td>
      <td class="n" data-l="Net PnL"><span class="${tone(r.netUsd)}">${signed(r.netUsd)} <small>${spct(r.netPct, 2)}</small></span></td>
      <td class="n" data-l="Delta vs lu"><span class="${tone(r.deltaUsd)}">${r.id === "you" ? "–" : signed(r.deltaUsd)}</span></td>
      <td class="n" data-l="Win rate">${r.winPct == null ? "–" : pct(r.winPct, 0)}</td><td class="n" data-l="Fee / IL">${r.feeIl == null ? "–" : r.feeIl.toFixed(2) + "×"}</td>
      <td class="n" data-l="Gas">${usd(r.gasUsd)}</td><td class="n" data-l="Swap">${usd(r.swapUsd)}</td><td class="n" data-l="TIR">${pct(r.tirPct, 0)}</td><td class="n" data-l="Max DD">${pct(r.maxDdPct)}</td>
      <td data-l="Status"><span class="${r.verdict === "UNGGUL" ? "pos" : r.verdict === "KALAH" ? "neg" : ""}">${verdict[r.verdict] || esc(r.verdict)}</span></td></tr>`).join("")}</tbody></table>`;
  }

  function board() {
    const b = scope === "live" ? data.liveBoard : data.leaderboard;
    const head = `<div class="pa-head"><h2>Ada strategi yang ngalahin lu?</h2><span class="pa-src paper">PAPER ARENA</span>${sample ? '<span class="pa-src sample">SAMPLE</span>' : ""}<span class="spacer"></span>
      ${sample ? '<button class="btn" data-a="sample">Tutup contoh</button>' : `<div class="seg" role="group" aria-label="Cakupan"><button data-scope="closed" class="${scope === "closed" ? "on" : ""}" aria-pressed="${scope === "closed"}">Selesai</button><button data-scope="live" class="${scope === "live" ? "on" : ""}" aria-pressed="${scope === "live"}">+ berjalan</button></div>`}</div>`;
    if (!b.rows.length) return head + `<div class="pa-state"><p>Belum ada race yang ${scope === "live" ? "berjalan atau selesai" : "selesai"}. ${data.open.length ? "Tutup race yang berjalan, atau tunggu max hold." : "Buka posisi di Zap (auto-shadow ikut jalan) atau mulai race manual di bawah."}</p><button class="btn" data-a="sample">Lihat contoh tampilan</button></div>`;
    return head + `<p class="pa-answer">${esc(b.headline)}</p>${table(b.rows)}
      <p class="pa-note">${b.races} race, ${b.tokens} koin. Delta cuma dari race yang ada setup lu. "Unggul" butuh minimal ${b.minTokens} koin dan tetap positif tanpa koin terbaiknya. Net sudah dipotong gas dan swap.</p>`;
  }

  function controls() {
    if (sample) return "";
    const s = data.settings, rows = ((state.data && state.data.rows) || []).slice(0, 200), g = data.gasAssumed[chainId()] || {};
    return `<div class="pa-sec"><div class="pa-form">
        <label class="chk"><input type="checkbox" id="paAuto" ${s.autoShadow ? "checked" : ""}> Auto-shadow tiap gue buka posisi</label>
        <label>Stop loss (%)<input class="sm" id="paSl" type="number" min="0.5" max="95" step="0.5" placeholder="mati" value="${s.stopLossPct ?? ""}"></label>
        <label>Max hold (jam)<input class="sm" id="paHold" type="number" min="0.5" step="1" placeholder="mati" value="${s.maxHoldHours ?? ""}"></label>
        <button class="btn" data-a="settings">Simpan</button></div>
      <p class="pa-note">Berlaku buat race baru. ${data.offline ? "Mode offline: candle nggak diambil, jadi race baru nggak bisa mulai. " : ""}Gas ${esc(chainName[chainId()])} per slice: buka ${usd(g.openSlice)}, tutup ${usd(g.closeSlice)} (${g.source === "assumed" ? "asumsi, bukan hasil ukur" : "setelan lu"}).</p>
      <details ${formOpen ? "open" : ""} id="paNew"><summary>Mulai race manual di ${esc(chainName[chainId()])}</summary><div class="pa-form" style="margin-top:10px">
        <label class="wide">Pool<select id="paPool">${rows.length ? rows.map(r => `<option value="${esc(r.pool)}" ${state.sel === r.pool ? "selected" : ""}>${esc(r.symbol)} / ${esc(r.quoteSymbol)} · ${Number(r.lpFeePct)}%</option>`).join("") : '<option value="">Daftar pool belum kebaca</option>'}</select></label>
        <label>Modal<input class="sm" id="paUsd" type="number" min="1" step="100" value="500"></label>
        <label class="chk"><input type="checkbox" id="paOwn" checked> Ikutkan setup gue</label>
        <label>Slice<input class="sm" id="paN" type="number" min="1" max="10" value="5"></label>
        <label>Mulai −%<input class="sm" id="paTop" type="number" min="0" max="90" value="0"></label>
        <label>Bottom −%<input class="sm" id="paBot" type="number" min="1" max="98" value="60"></label>
        <button class="btn primary" data-a="launch" ${rows.length && !data.offline ? "" : "disabled"}>Mulai race paper</button></div></details>
      <p class="pa-note" id="paMsg" role="status"></p></div>`;
  }

  function races() {
    const you = r => r.strategies.find(s => s.id === "you"), best = r => r.strategies.filter(s => s.id !== "you").sort((a, b) => b.netUsd - a.netUsd)[0];
    const line = r => { const y = you(r), b = best(r); return `<button class="pa-race" data-race="${esc(r.id)}" aria-pressed="${r.id === sel}">
        <span><b>${esc(r.symbol)}</b><small>${esc(chainName[r.chain])} · ${usd(r.capitalUsd)} · ${esc({ real: "posisi real", practice: "practice", standalone: "manual", wallet: "range wallet lain", sample: "contoh" }[r.source] || r.source)}</small></span>
        <span class="pa-num ${y ? tone(y.netUsd) : ""}"><small>${r.source === "wallet" ? "Wallet" : "Lu"}</small>${y ? signed(y.netUsd) : "–"}</span><span class="pa-num ${tone(b.netUsd)}"><small>${esc(b.name)}</small>${signed(b.netUsd)}</span>
        <span class="pa-num"><small>${r.live ? "berjalan" : esc(r.reason)}</small>${hours(r.hours)}</span><span class="pa-tag">${r.live ? (r.error ? "error" : r.feedStatus === "rate_limited" || r.feedStatus === "stale" ? "candle telat" : "jalan") : "terkunci"}</span></button>`; };
    const wait = p => `<div class="pa-race wait"><span><b>${esc(p.symbol)}</b><small>${esc(chainName[p.chain])} · ${usd(p.capitalUsd)}</small></span><span class="${p.failed ? "neg" : "muted"}">${esc(p.note)}</span><button class="btn" data-close="${esc(p.id)}">Batalkan</button></div>`;
    const n = data.pending.length + data.open.length + data.closed.length;
    return n ? `<div class="pa-sec"><h2>Race per koin</h2><div class="pa-races">${data.pending.map(wait).join("")}${data.open.map(line).join("")}${data.closed.slice(0, allClosed ? 50 : 6).map(line).join("")}</div>${data.closed.length > 6 && !allClosed ? `<div><button class="btn" data-a="all">Tampilkan ${data.closed.length} race terakhir</button></div>` : ""}</div>` : "";
  }

  function inspector() {
    if (!race) return sample && sel ? `<p class="pa-note">Contoh grafik cuma ada di race pertama.</p>` : "";
    const L = race.levels || {};
    return `<div class="pa-sec" id="paInspect"><div class="pa-head"><h2>${esc(race.symbol)}</h2><span class="pa-tag">${esc(chainName[race.chain])}</span><span class="pa-tag">${esc(race.regime)}</span><span class="spacer"></span>${race.live ? `<button class="btn danger" data-close="${esc(race.id)}">Tutup race, kunci PnL</button>` : ""}</div>
      <p class="pa-note">${esc(L.rationale || "")}</p>${(race.warnings || []).map(w => `<p class="pa-note warn">${esc(w)}</p>`).join("")}
      <div class="pa-two"><div class="pa-sec"><h3>Net PnL sejak entry</h3><div id="paCurve"></div></div><div class="pa-sec"><h3>Range tiap strategi</h3><div id="paBands"></div></div></div>
      <table class="pa-table"><thead><tr><th scope="col">Strategi</th><th scope="col">Range</th><th scope="col">Net</th><th scope="col">Fee</th><th scope="col">IL</th><th scope="col">Gas</th><th scope="col">Swap</th><th scope="col">TIR</th><th scope="col">Max DD</th></tr></thead><tbody>${race.strategies.map(s => `<tr class="${s.id === "you" ? "you" : ""}"><td><span>${key(s.id)}${esc(s.name)}</span> ${s.openable === "paper-only" ? poTag : ""}</td>
        <td class="n" data-l="Range">${spct(s.loPct)} … ${spct(s.hiPct)}</td><td class="n" data-l="Net"><span class="${tone(s.netUsd)}">${signed(s.netUsd)}</span></td><td class="n" data-l="Fee">${usd(s.feesUsd)}</td><td class="n" data-l="IL">${usd(s.ilUsd)}</td><td class="n" data-l="Gas">${usd(s.gasUsd)}</td><td class="n" data-l="Swap">${usd(s.swapUsd)}</td><td class="n" data-l="TIR">${pct(s.tirPct, 0)}</td><td class="n" data-l="Max DD">${pct(s.maxDdPct)}</td></tr>`).join("")}</tbody></table></div>`;
  }

  function paint() {
    if (!shown || tab !== "arena") return;
    const m = at("#paMain");
    if (err && !data) { m.innerHTML = `<div class="pa-state err" role="alert"><p>Arena gagal dimuat: ${esc(err)}. Posisi real nggak kepengaruh.</p><button class="btn" data-a="retry">Coba lagi</button></div>`; return; }
    if (at("#paNew")) formOpen = at("#paNew").open;
    const y = scrollY;
    m.innerHTML = (err ? `<p class="pa-note warn" role="alert">Gagal refresh: ${esc(err)}. Ini data terakhir.</p>` : "") + `<div class="pa-sec">${board()}</div>` + controls() + races() + inspector();
    charts();
    scrollTo(0, y);
  }

  function charts() {
    if (!race || !at("#paCurve")) return;
    curve(at("#paCurve")); bands(at("#paBands"));
  }
  function curve(box) {
    const pts = race.curve, ids = race.strategies.map(s => s.id);
    if (pts.length < 2) { box.innerHTML = `<p class="pa-note">Nunggu candle 5 menit pertama setelah entry.</p>`; return; }
    const W = Math.max(260, box.clientWidth), H = 240, L = 48, R = 30, T = 8, B = 22, t0 = pts[0][0], t1 = pts[pts.length - 1][0];
    const vals = pts.flatMap(p => p.slice(2)), pad = (Math.max(...vals) - Math.min(...vals)) * .06 || 1, lo = Math.min(0, ...vals) - pad, hi = Math.max(0, ...vals) + pad;
    const X = t => L + (t - t0) / (t1 - t0) * (W - L - R), Y = v => T + (hi - v) / (hi - lo) * (H - T - B);
    const raw = (hi - lo) / 5, mag = 10 ** Math.floor(Math.log10(raw)), st = [1, 2, 5, 10].find(k => k * mag >= raw) * mag;
    let g = ""; for (let v = Math.ceil(lo / st) * st; v <= hi; v += st) { const z = Math.abs(v) < st / 1e6; g += `<line class="${z ? "zero" : "grid"}" x1="${L}" x2="${W - R}" y1="${Y(v)}" y2="${Y(v)}"/><text x="${L - 6}" y="${Y(v) + 4}" text-anchor="end">${z ? "$0" : (v < 0 ? "−$" : "$") + Math.abs(v).toFixed(st < 1 ? 1 : 0)}</text>`; }
    const last = pts[pts.length - 1], ends = ids.map((id, i) => ({ id, y: Y(last[2 + i]) })).sort((a, b) => a.y - b.y);
    ends.forEach((e, i) => { if (i) e.y = Math.max(e.y, ends[i - 1].y + 12); });
    const over = ends[ends.length - 1].y - (H - B); if (over > 0) for (let i = ends.length - 1; i >= 0; i--) ends[i].y = Math.min(ends[i].y, H - B - (ends.length - 1 - i) * 12);
    const h = (t1 - t0) / 3600;
    // Your line is drawn last and thicker: it is the one every other line is compared with.
    const order = ids.map((id, i) => [id, i]).reverse();
    box.innerHTML = `<svg class="pa-plot" tabindex="0" role="img" aria-label="Net PnL ${ids.length} strategi selama ${hours(h)}. Angka akhir ada di tabel." viewBox="0 0 ${W} ${H}" height="${H}">${g}
      ${order.map(([id, i]) => `<path class="ln ${focus && focus !== id ? "dim" : ""}" stroke="${color(id)}" ${id === "you" ? 'style="stroke-width:3"' : ""} d="${pts.map((p, k) => (k ? "L" : "M") + X(p[0]).toFixed(1) + "," + Y(p[2 + i]).toFixed(1)).join("")}"/>`).join("")}
      ${ends.map(e => `<text class="lab" x="${W - R + 5}" y="${e.y + 4}">${SHORT[e.id]}</text>`).join("")}
      <text x="${L}" y="${H - 5}">entry</text><text x="${W - R}" y="${H - 5}" text-anchor="end">${hours(h)}</text><line id="paX" class="zero" y1="${T}" y2="${H - B}" x1="-9" x2="-9"/></svg>
      <div class="ps-read" id="paWhen"></div><div class="pa-legend" role="group" aria-label="Sorot strategi">${ids.map(id => `<button data-focus="${id}" aria-pressed="${focus === id}">${key(id)}${esc(race.strategies.find(s => s.id === id).name)} <b id="paV-${id}"></b></button>`).join("")}</div>`;
    const svg = box.querySelector("svg"); let cur = pts.length - 1;
    const read = (k, line) => { cur = Math.min(pts.length - 1, Math.max(0, k)); const p = pts[cur], x = line ? X(p[0]) : -9; box.querySelector("#paX").setAttribute("x1", x); box.querySelector("#paX").setAttribute("x2", x);
      box.querySelector("#paWhen").textContent = `${line ? "Jam ke-" + ((p[0] - t0) / 3600).toFixed(1) : "Terakhir"} · harga ${spct((p[1] - 1) * 100)}`; ids.forEach((id, i) => { box.querySelector("#paV-" + id).textContent = signed(p[2 + i]); }); };
    svg.onpointermove = svg.onpointerdown = e => { const b = svg.getBoundingClientRect(), t = t0 + ((e.clientX - b.left) * W / b.width - L) / (W - L - R) * (t1 - t0); read(pts.reduce((m, p, i) => Math.abs(p[0] - t) < Math.abs(pts[m][0] - t) ? i : m, 0), true); };
    svg.onpointerleave = () => read(pts.length - 1, false);
    svg.onkeydown = e => { if (e.key === "ArrowLeft" || e.key === "ArrowRight") { e.preventDefault(); read(cur + (e.key === "ArrowRight" ? 1 : -1), true); } };
    read(pts.length - 1, false);
  }
  function bands(box) {
    const L0 = race.levels || {}, B = race.bands || {}, ids = race.strategies.map(s => s.id);
    const W = Math.max(260, box.clientWidth), row = 24, T = 62, L = 30, R = 10, H = T + ids.length * row + 24;
    const ta = ids.filter(i => i !== "you").flatMap(i => (B[i] || []).flat().filter((_, k) => k % 3 < 2));
    const now = (race.price - 1) * 100, levels = [["Support", L0.supportPct], ["VWAP", L0.vwapPct], ["Spot", 0], ["Resistance", L0.resistancePct]].filter(l => l[1] != null);
    let lo = Math.min(...ta, ...levels.map(l => l[1]), now), hi = Math.max(...ta, ...levels.map(l => l[1]), now); const pad = (hi - lo) * .06 || 1; lo -= pad; hi += pad;
    const X = v => L + (Math.min(hi, Math.max(lo, v)) - lo) / (hi - lo) * (W - L - R);
    levels.sort((a, b) => a[1] - b[1]);
    // Labels take the first of three rows where they do not touch the previous one.
    const free = [-1e9, -1e9, -1e9, -1e9];
    const lab = levels.map(([n, v]) => { const text = v ? `${n} ${spct(v)}` : n, w = text.length * 6.6, x = Math.min(W - R - w / 2, Math.max(L + w / 2, X(v))); let k = free.findIndex(e => x - w / 2 > e + 6); if (k < 0) k = 3; free[k] = x + w / 2; return `<line x1="${X(v)}" x2="${X(v)}" y1="${16 + k * 13}" y2="${H - 22}" stroke="${n === "Spot" ? "var(--text)" : "var(--line-strong)"}" stroke-dasharray="${n === "Spot" ? "" : "3 3"}"/><text class="lab" x="${x}" y="${12 + k * 13}" text-anchor="middle">${text}</text>`; }).join("");
    box.innerHTML = `<svg class="pa-plot" role="img" aria-label="Range tiap strategi dalam persen dari harga entry. ${levels.map(l => l[0] + " " + spct(l[1])).join(", ")}." viewBox="0 0 ${W} ${H}" height="${H}">${lab}<line x1="${X(now)}" x2="${X(now)}" y1="${T}" y2="${H - 22}" stroke="var(--yellow)" stroke-width="2"/>
      ${ids.map((id, i) => { const y = T + i * row, bs = B[id] || [], deep = Math.min(...bs.map(b => b[0])); return `<text class="lab" x="0" y="${y + 13}">${SHORT[id]}</text>${bs.map(([a, b]) => X(b) - X(a) > .5 ? `<rect x="${X(a) + 1}" width="${Math.max(1, X(b) - X(a) - 2)}" y="${y + 3}" height="13" rx="2" fill="${color(id)}" opacity="${focus && focus !== id ? .2 : .85}"><title>${spct(a)} … ${spct(b)}</title></rect>` : "").join("")}${deep < lo ? `<text x="${L + 6}" y="${y + 13}" style="fill:var(--bg);font-weight:700">← ${pct(deep, 0)}</text>` : ""}`; }).join("")}
      <text x="${Math.min(W - 60, Math.max(L + 50, X(now)))}" y="${H - 6}" text-anchor="middle">harga ${race.live ? "sekarang" : "akhir"} ${spct(now)}</text></svg>
      <p class="pa-note">Persen dari harga entry. Tiap kotak satu slice.</p>`;
  }

  async function act(btn, fn) {
    btn.disabled = true;
    try { const d = await fn(); if (d && d.ok === false) throw Error(d.error || "gagal"); return d; }
    catch (e) { const el = at("#paMsg"); if (el) { el.textContent = "✗ " + (e.message || e); el.className = "pa-note neg"; } else toast("✗ " + (e.message || e)); return null; }
    finally { btn.disabled = false; }
  }
  const val = id => at(id).value.trim();
  async function click(e) {
    const b = e.target.closest("button"); if (!b) return;
    if (b.dataset.scope) { scope = b.dataset.scope; return paint(); }
    if (b.dataset.focus) { focus = focus === b.dataset.focus ? null : b.dataset.focus; charts(); return at(`[data-focus="${b.dataset.focus}"]`).focus(); }
    if (b.dataset.race) { sel = b.dataset.race; race = null; await refresh(); at(`[data-race="${sel}"]`)?.focus({ preventScroll: true }); return at("#paInspect")?.scrollIntoView({ block: "start" }); }
    if (b.dataset.close) { if (await act(b, () => post("/api/paper-arena/close", { id: b.dataset.close }))) refresh(); return; }
    if (b.dataset.a === "all") { allClosed = true; return paint(); }
    if (b.dataset.a === "retry") { err = null; return refresh(); }
    if (b.dataset.a === "sample") { sample = !sample; data = race = sel = null; return refresh(); }
    if (b.dataset.a === "settings") { if (await act(b, () => post("/api/paper-arena/settings", { autoShadow: at("#paAuto").checked, stopLossPct: val("#paSl") || null, maxHoldHours: val("#paHold") || null }))) { await refresh(); at("#paMsg").textContent = "Tersimpan."; } return; }
    if (b.dataset.a === "launch") {
      const row = state.data.rows.find(r => r.pool === val("#paPool"));
      const setup = at("#paOwn").checked ? { slices: +val("#paN"), top: +val("#paTop"), bottom: +val("#paBot") } : null;
      if (await act(b, () => post("/api/paper-arena/launch", { pool: row.pool, usd: +val("#paUsd"), setup }))) { await refresh(); at("#paMsg").textContent = "Race masuk antrean, mulai begitu candle kebaca."; }
    }
  }
  let rs = null;
  addEventListener("resize", () => { clearTimeout(rs); rs = setTimeout(() => { if (shown && tab === "arena") charts(); }, 120); });
  return { show, refresh };
})();

/* Payoff simulator in the pool detail, above the Zap buttons. All math runs in core/payoff.py; this
   file draws it. "Apply TA Range" only fills the Zap form: opening still needs the normal clicks. */
window.PayoffSim = (function () {
  const node = document.createElement("div");
  node.className = "dsec ps";
  let row = null, chain = null, ta = null, sim = null, smart = null, seq = 0, timer = null, tries = 0, note = null;
  const ctl = { width: null, slices: 3, usd: 500, hours: 24, stop: 15, shape: "ta" };
  const usd2 = v => v == null || !isFinite(v) ? "--" : (v < 0 ? "−$" : "$") + Math.abs(v).toFixed(Math.abs(v) >= 1000 ? 0 : 2);
  const signed = v => (v > 0 ? "+" : "") + usd2(v);
  const pc = v => (v > 0 ? "+" : v < 0 ? "−" : "") + Math.abs(v).toFixed(1) + "%";
  const tone = v => v > 0 ? "pos" : v < 0 ? "neg" : "";
  const $n = s => node.querySelector(s);
  // The sheet may be replaced while a request is out: only the newest answer for this pool counts.
  const current = (n, p) => n === seq && row && row.pool === p;

  function pool() {                              // a search hit may not be in the server's pool cache
    const k = ["pool", "token", "symbol", "quoteSymbol", "quoteUsd", "solUsd", "priceUsd", "lpFeePct", "tvlUsd", "tickSpacing", "binStep"];
    return Object.fromEntries(k.filter(x => row[x] != null).map(x => [x, row[x]]));
  }

  function mount(r) {
    const at = document.querySelector("#detail .zapbig");
    if (!at) return;
    at.before(node);
    if (row && row.pool === r.pool && chain === chainId()) { row = r; return; }
    row = r; chain = chainId(); ta = sim = smart = note = null; tries = 0; ctl.width = null; ctl.shape = "ta";
    ctl.usd = Math.round((state.data && state.data.sizeUsd) || 500);
    frame(); load();
  }

  function frame() {
    node.innerHTML = `<div class="dsech"><h3>Simulator payoff</h3><span class="pa-src paper">PAPER</span></div>
      <div id="psTa" aria-live="polite"></div>
      <div id="psBody" class="hidden">
        <div class="ps-ctl">
          <label><span>Lebar range <output id="psWOut"></output></span><input type="range" id="psW" min="1" max="90" step="0.5"></label>
          <label><span>Jumlah slice <output id="psNOut"></output></span><input type="range" id="psN" min="1" max="5" step="1" value="${ctl.slices}"></label>
          <label><span>Horizon <output id="psHOut"></output></span><input type="range" id="psH" min="1" max="168" step="1" value="${ctl.hours}"></label>
          <label>Modal (USD)<input type="number" id="psUsd" min="1" step="50" inputmode="decimal" value="${ctl.usd}"></label>
        </div>
        <div class="ps-row" style="margin:10px 0">
          <div class="seg" role="group" aria-label="Bentuk range"><button data-shape="ta">Dua sisi (TA)</button><button data-shape="bid">Bid-only (ladder)</button></div>
          <button class="btn" id="psSmart">Range Smart Wallet S/A</button>
        </div>
        <div id="psChart"></div>
      </div>`;
    $n("#psW").oninput = e => { ctl.width = +e.target.value; outs(); ask(); };
    $n("#psN").oninput = e => { ctl.slices = +e.target.value; outs(); ask(); };
    $n("#psH").oninput = e => { ctl.hours = +e.target.value; outs(); ask(); };
    $n("#psUsd").oninput = e => { ctl.usd = +e.target.value; ask(); };
    node.querySelectorAll("[data-shape]").forEach(b => b.onclick = () => { ctl.shape = b.dataset.shape; outs(); ask(); });
    $n("#psSmart").onclick = loadSmart;
  }
  function outs() {
    if (ctl.width != null) $n("#psW").value = ctl.width;
    $n("#psWOut").textContent = ctl.width == null ? "--" : "−" + ctl.width.toFixed(1) + "%";
    $n("#psNOut").textContent = ctl.slices;
    $n("#psHOut").textContent = ctl.hours + " jam";
    node.querySelectorAll("[data-shape]").forEach(b => { const on = b.dataset.shape === ctl.shape; b.classList.toggle("on", on); b.setAttribute("aria-pressed", on); });
  }

  async function load() {
    const n = ++seq, p = row.pool;
    if (!ta) $n("#psTa").innerHTML = `<p class="pa-note">Baca candle dan hitung support, ATR, VWAP…</p>`;
    let d;
    try { d = await getJson("/api/ta-range?" + new URLSearchParams(pool()), null, 15000); }
    catch (e) { d = { ok: false, error: e.message }; }
    if (!current(n, p)) return;
    if (d.ok && d.ta) { ta = d; ctl.width = Math.min(90, Math.max(1, -d.ta.bottomPct)); paintTa(); $n("#psBody").classList.remove("hidden"); outs(); ask(0); return; }
    const wait = d.status === "loading" ? 3 : d.status === "rate_limited" ? Math.max(15, d.retryIn || 60) : 0;
    const msg = d.status === "loading" ? "Baca candle dan hitung support, ATR, VWAP…" : d.error || "Analisa teknikal belum tersedia.";
    $n("#psTa").innerHTML = `<p class="pa-note">${esc(msg)}${wait > 3 ? ` Dicoba lagi dalam ${Math.round(wait)} detik.` : ""}</p>` + (wait ? "" : `<button class="btn" id="psRetry">Coba lagi</button>`);
    if (wait && ++tries < 12) setTimeout(() => { if (current(n, p) && node.isConnected) load(); }, wait * 1000);
    else if (wait) $n("#psTa").innerHTML = `<p class="pa-note">Candle belum bisa diambil.</p><button class="btn" id="psRetry">Coba lagi</button>`;
    if ($n("#psRetry")) $n("#psRetry").onclick = () => { tries = 0; load(); };
  }

  function paintTa() {
    const t = ta.ta, a = ta.apply;
    $n("#psTa").innerHTML = `<div class="ps-row"><span class="pa-tag">${esc(t.regime)}</span><b class="ps-num">${pc(t.bottomPct)} … ${pc(t.topPct)}</b>
        <span class="spacer"></span><button class="btn primary" id="psApply" ${a.ok ? "" : "disabled"}>Apply TA Range</button></div>
      <p class="pa-note" style="margin-top:6px">${esc(t.rationale)}</p>
      <p class="pa-note">${a.ok ? `Apply mengisi form Zap: 0% sampai −${a.bottom.toFixed(1)}%, ${ctl.slices} slice.${a.upsideDropped ? ` Sisi atas +${a.upsidePct.toFixed(1)}% nggak ikut: ladder live bid-only, jadi sisi itu <span class="pa-tag po">paper-only</span>.` : ""}` : esc(a.error)}</p>`;
    $n("#psApply").onclick = apply;
  }
  function apply() {
    const a = ta.apply;
    if (!a.ok || !(a.bottom > a.top)) return;
    openZap(row, ctl.usd > 0 ? ctl.usd : 500);
    for (const [id, v] of [["#zSlices", ctl.slices], ["#zTop", a.top], ["#zBottom", a.bottom]]) document.querySelector(id).value = v;
    document.querySelector("#zBottom").dispatchEvent(new Event("input"));
  }

  function ask(ms = 220) { clearTimeout(timer); timer = setTimeout(run, ms); }
  async function run() {
    const n = ++seq, p = row.pool;
    paintTa();
    if (!(ctl.usd >= 1)) { note = "Isi modal minimal $1."; sim = null; return draw(); }
    try {
      const d = await post("/api/payoff", { pool: p, row: pool(), usd: ctl.usd, slices: ctl.slices, hours: ctl.hours, widthPct: ctl.width, shape: ctl.shape, stopLossPct: ctl.stop });
      if (!current(n, p)) return;
      sim = d.ok && d.sim ? d : null;
      note = sim ? null : d.error || "Simulasi belum tersedia.";
    } catch (e) { if (!current(n, p)) return; sim = null; note = e.message; }
    draw();
  }
  async function loadSmart() {
    if (smart) { smart = null; return draw(); }
    const p = row.pool, b = $n("#psSmart");
    b.disabled = true;
    let d;
    try { d = await getJson("/api/smart-ranges?pool=" + encodeURIComponent(p), null, 45000); }
    catch (e) { d = { rows: [], note: e.message }; }
    b.disabled = false;
    if (!row || row.pool !== p) return;
    smart = { rows: d.rows || [], note: d.error || d.note || "" };
    draw();
  }

  function draw() {
    const box = $n("#psChart");
    if (!sim) { box.innerHTML = `<p class="pa-note" role="alert">${esc(note || "")}</p>`; return; }
    const s = sim.sim, W = Math.max(280, box.clientWidth || 340), rows = (smart && smart.rows.slice(0, 5)) || [], H = 210 + rows.length * 10;
    const L = 46, R = 10, T = 22, B = 24 + rows.length * 10, pts = s.curve;
    const x0 = pts[0].pct, x1 = pts[pts.length - 1].pct;
    const all = pts.flatMap(p => [p.netUsd, p.hodlUsd]), pad = (Math.max(...all) - Math.min(...all)) * .08 || 1;
    const y0 = Math.min(0, ...all) - pad, y1 = Math.max(0, ...all) + pad;
    const X = v => L + (Math.min(x1, Math.max(x0, v)) - x0) / (x1 - x0) * (W - L - R), Y = v => T + (y1 - v) / (y1 - y0) * (H - T - B);
    const path = k => pts.map((p, i) => (i ? "L" : "M") + X(p.pct).toFixed(1) + "," + Y(p[k]).toFixed(1)).join("");
    const step = [1, 2, 5, 10, 20, 25, 50, 100].find(z => (x1 - x0) / z <= W / 70) || 200;
    let ticks = ""; for (let v = Math.ceil(x0 / step) * step; v <= x1; v += step) ticks += `<text x="${X(v)}" y="${H - 6}" text-anchor="middle">${v ? pc(v).replace(".0", "") : "spot"}</text>`;
    const stop = s.stopPct == null ? "" : `<line x1="${X(s.stopPct)}" x2="${X(s.stopPct)}" y1="${T}" y2="${H - B}" stroke="var(--red)" stroke-dasharray="4 3"/><text x="${X(s.stopPct) + 4}" y="${H - B - 6}">stop −${ctl.stop}%</text>`;
    box.innerHTML = `<svg class="pa-plot" tabindex="0" role="img" aria-label="Net PnL LP dibanding HODL menurut harga akhir. ${s.breakevens.length ? "Breakeven di " + s.breakevens.map(pc).join(" dan ") : "Nggak ada breakeven di rentang ini"}." viewBox="0 0 ${W} ${H}" height="${H}">
        <rect x="${X(sim.loPct)}" width="${Math.max(1, X(sim.hiPct) - X(sim.loPct))}" y="${T}" height="${H - T - B}" fill="var(--surface-3)" opacity=".7"/>
        <text x="${(X(sim.loPct) + X(sim.hiPct)) / 2}" y="${T - 8}" text-anchor="middle">range</text>
        <line class="zero" x1="${L}" x2="${W - R}" y1="${Y(0)}" y2="${Y(0)}"/><text x="${L - 6}" y="${Y(0) + 4}" text-anchor="end">$0</text>
        <text x="${L - 6}" y="${Y(y1 - pad) + 4}" text-anchor="end">${usd2(y1 - pad).split(".")[0]}</text><text x="${L - 6}" y="${Y(y0 + pad) + 4}" text-anchor="end">${y0 + pad < -.5 ? usd2(y0 + pad).split(".")[0] : ""}</text>
        <line class="grid" x1="${X(0)}" x2="${X(0)}" y1="${T}" y2="${H - B}"/>${stop}
        <path class="ln" d="${path("hodlUsd")}" stroke="var(--muted)" stroke-dasharray="5 4"/><path class="ln" d="${path("netUsd")}" stroke="var(--s-s1)"/>
        ${s.breakevens.map(b => `<circle cx="${X(b)}" cy="${Y(0)}" r="4" fill="var(--s-s1)" stroke="var(--panel)" stroke-width="2"/>`).join("")}
        ${rows.map((r, i) => `<rect x="${X(r.loPct)}" width="${Math.max(2, X(r.hiPct) - X(r.loPct))}" y="${H - B + 6 + i * 10}" height="6" rx="2" fill="var(--purple)"><title>Grade ${esc(r.grade)} ${pc(r.loPct)} … ${pc(r.hiPct)}</title></rect>`).join("")}
        ${ticks}<line id="psX" class="zero" y1="${T}" y2="${H - B}" x1="-9" x2="-9"/></svg>
      <div class="ps-row" style="font-size:12px"><span><i class="pa-key" style="--c:var(--s-s1)"></i>LP net</span><span><i class="pa-key" style="--c:var(--muted)"></i>HODL</span>${rows.length ? `<span><i class="pa-key" style="--c:var(--purple)"></i>Smart Wallet S/A (${rows.length})</span>` : ""}</div>
      <div class="ps-read" id="psRead" aria-live="polite"></div>
      ${smart && !rows.length ? `<p class="pa-note">${esc(smart.note)}</p>` : ""}
      <div class="ps-ev" style="margin:8px 0">${[["bear", "Bear"], ["base", "Base"], ["bull", "Bull"]].map(([k, l]) => `<div><small>${l} ${pc(s.scenarios[k].pct)}</small><b class="${tone(s.scenarios[k].netUsd)}">${signed(s.scenarios[k].netUsd)}</b></div>`).join("")}<div><small>EV tanpa arah</small><b class="${tone(s.evUsd)}">${signed(s.evUsd)}</b></div></div>
      <p class="pa-note">${sim.openable === "paper-only" ? `<span class="pa-tag po">paper-only</span> Range ini nyentuh harga di atas spot, Zap nggak bisa buka. ` : ""}Net sudah dipotong gas ${sim.slices.length} slice (${esc(sim.gas.source === "assumed" ? "asumsi" : sim.gas.source)}), swap masuk dan keluar. Fee pakai median volume per jam 24 jam terakhir (${usd2(s.volUsdHour)}), bukan ramalan.</p>`;
    const svg = $n("svg"); let at = pts.reduce((m, p, i) => Math.abs(p.pct) < Math.abs(pts[m].pct) ? i : m, 0);
    const show = i => { at = Math.min(pts.length - 1, Math.max(0, i)); const p = pts[at]; $n("#psX").setAttribute("x1", X(p.pct)); $n("#psX").setAttribute("x2", X(p.pct));
      $n("#psRead").textContent = `Harga ${pc(p.pct)}: LP ${signed(p.netUsd)} · HODL ${signed(p.hodlUsd)} · fee ${usd2(p.feesUsd)} · IL ${usd2(p.ilUsd)}`; };
    svg.onpointermove = svg.onpointerdown = e => { const b = svg.getBoundingClientRect(), v = x0 + ((e.clientX - b.left) * W / b.width - L) / (W - L - R) * (x1 - x0); show(pts.reduce((m, p, i) => Math.abs(p.pct - v) < Math.abs(pts[m].pct - v) ? i : m, 0)); };
    svg.onkeydown = e => { if (e.key === "ArrowLeft" || e.key === "ArrowRight") { e.preventDefault(); show(at + (e.key === "ArrowRight" ? 2 : -2)); } };
    show(at);
  }
  addEventListener("resize", () => { if (node.isConnected && sim) draw(); });
  return { mount };
})();

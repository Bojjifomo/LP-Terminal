/* Catatan: the profit curve and the calendar (core/pnl_calendar.py). Drawn into #pnlDays by net_journal.js. */
window.PnlDays = (function () {
  const NAME = { elysium: "Elysium", rh: "Robinhood", solana: "Solana", bnb: "BNB", ink: "Ink", xlayer: "X Layer" };
  const MONTHS = ["Januari", "Februari", "Maret", "April", "Mei", "Juni", "Juli", "Agustus", "September", "Oktober", "November", "Desember"];
  const H = 148, TOP = 20, BOTTOM = 20;
  let data = null, days = 30, month = null, picked = null, seq = 0, timer = null, pts = [], width = 0;
  const box = () => document.getElementById("pnlDays"), hero = () => document.getElementById("pnlHero");
  const num = (v, d) => Math.abs(v).toLocaleString("id-ID", { minimumFractionDigits: d, maximumFractionDigits: d });
  const usd = v => `${v > 0 ? "+" : v < 0 ? "-" : ""}$${num(v, 2)}`;
  const tone = v => v > 0 ? "pos" : v < 0 ? "neg" : "";
  const money = v => `<b class="${tone(v)}">${usd(v)}</b>`;
  // A calendar cell is 48 px wide on a phone: whole dollars, thousands as "1,2rb".
  const tiny = v => { const a = Math.abs(v), s = v > 0 ? "+" : v < 0 ? "-" : ""; return s + (a >= 999.5 ? num(a / 1000, a >= 9950 ? 0 : 1) + "rb" : num(a, a < 9.95 ? 1 : 0)); };
  const dayName = d => `${+d.slice(8)} ${MONTHS[+d.slice(5, 7) - 1]} ${d.slice(0, 4)}`;

  async function load() {
    const mine = ++seq;
    clearTimeout(timer);
    let got;
    try { got = await getJson(`/api/pnl-days?days=${days}`, null, 30000); } catch (e) { got = { failed: e.message }; }
    if (mine !== seq) return;
    if (got.failed && data && !data.failed) got = { ...data, stale: got.failed };
    data = got;
    if (!month && data.trades) month = (data.trades.length ? data.trades[data.trades.length - 1].day : data.today).slice(0, 7);
    paint();
    if ((data.reading || []).length) timer = setTimeout(() => box() && box().offsetParent && load(), 20000);
  }

  /* ---- curve: one point per day, what the closed positions add up to from zero ---- */
  function points(d) {
    const rows = d.trades.filter(t => t.t >= d.from), by = {}, out = [{ sum: 0, n: 0 }];
    for (const t of rows) { const x = by[t.day] = by[t.day] || { net: 0, n: 0, old: false }; x.net += t.netUsd; x.n++; x.old = x.old || t.old; }
    const at = new Date(d.from * 1000);
    at.setHours(12, 0, 0, 0);
    for (let sum = 0, i = 0; i < 5000; i++, at.setDate(at.getDate() + 1)) {
      const key = `${at.getFullYear()}-${String(at.getMonth() + 1).padStart(2, "0")}-${String(at.getDate()).padStart(2, "0")}`, x = by[key];
      out.push({ day: key, sum: sum += x ? x.net : 0, net: x ? x.net : 0, n: x ? x.n : 0, old: !!(x && x.old) });
      if (key >= d.today) break;
    }
    return out;
  }
  // A long range shares bins: several days stand in one, which shows where the last of them ended.
  function bins(p, most) {
    const days = p.slice(1), step = Math.ceil(days.length / most), out = [];
    for (let end = days.length; end > 0; end -= step) {
      const part = days.slice(Math.max(0, end - step), end);
      out.unshift({ ...part[part.length - 1], from: part[0].day, net: part.reduce((n, x) => n + x.net, 0), n: part.reduce((n, x) => n + x.n, 0), old: part.some(x => x.old) });
    }
    const last = out.reduce((n, x, i) => x.old ? i : n, -1);       // a total that holds an estimate is one until the last of them is in
    out.forEach((x, i) => { x.old = i <= last; });
    return out;
  }
  function draw(list, w, h, top, bottom, pad) {
    const lo = Math.min(0, ...list.map(x => x.sum)), hi = Math.max(0, ...list.map(x => x.sum)), tall = hi - lo || 1, wide = (w - pad * 2) / list.length, gap = wide > 9 ? 2.5 : 1.5;
    const y = v => top + (hi - v) / tall * (h - top - bottom), zero = y(0);
    list.forEach((x, i) => { x.x = pad + (i + .5) * wide; x.y = y(x.sum); });
    return { lo, hi, zero, svg: list.map(x => { const high = Math.max(2, Math.abs(x.y - zero)); return `<rect class="pd-bin${x.old ? " old" : ""}" x="${(x.x - (wide - gap) / 2).toFixed(1)}" y="${(x.sum >= 0 ? zero - high : zero).toFixed(1)}" width="${(wide - gap).toFixed(1)}" height="${high.toFixed(1)}" rx="1.5"/>`; }).join("") };
  }
  function curve() {
    width = Math.max(260, hero().closest(".sk-hero").clientWidth);
    pts = bins(points(data), width > 700 ? 120 : 60);
    const { lo, hi, zero, svg } = draw(pts, width, H, TOP, BOTTOM, width > 700 ? 22 : 16), end = pts[pts.length - 1], low = pts.find(p => p.sum === lo), high = pts.find(p => p.sum === hi);
    const tag = (p, y) => `<text x="${Math.min(width - 50, Math.max(50, p.x)).toFixed(1)}" y="${y.toFixed(1)}" text-anchor="middle">${usd(p.sum)}</text>`;
    return `<svg id="pdCurve" width="${width}" height="${H}" viewBox="0 0 ${width} ${H}" role="img" aria-label="Kurva untung, berakhir di ${usd(end.sum)}. Angka per hari ada di kalender.">
      <defs><pattern id="pdOld" width="4" height="4" patternUnits="userSpaceOnUse" patternTransform="rotate(45)"><rect width="1.5" height="4" fill="#0b0d0a"/></pattern></defs>
      ${svg}<line class="pd-zero" x1="0" x2="${width}" y1="${zero.toFixed(1)}" y2="${zero.toFixed(1)}"/>
      ${high && hi > 0 && high !== end ? tag(high, high.y - 6) : ""}${low && lo < 0 && low !== end ? tag(low, low.y + 15) : ""}</svg>`;
  }
  const mood = v => { const el = hero()?.closest(".sk-hero"); if (el) el.className = `sk-hero ${v > 0 ? "up" : v < 0 ? "down" : ""}`; };
  function still() {
    const r = data.range, wins = data.trades.filter(t => t.t >= data.from && t.netUsd > 0).length;
    return `<div class="sk-lab">Untung bersih${days ? `, ${days} hari terakhir` : ", semua waktu"}</div><div class="sk-num nj-big">${usd(r.netUsd)}</div>
      <div class="sk-say">${wins} dari ${r.n} posisi untung${r.oldN ? `, ${r.oldN} dari riwayat lama` : ""}</div>`;
  }
  const at = p => `<div class="sk-lab">Sampai ${dayName(p.day)}</div><div class="sk-num nj-big">${usd(p.sum)}</div>
      <div class="sk-say">${p.n ? `${p.from === p.day ? "Hari itu" : `Sejak ${+p.from.slice(8)} ${MONTHS[+p.from.slice(5, 7) - 1]}`} ${usd(p.net)} dari ${p.n} posisi` : "Nggak ada yang ditutup"}</div>`;
  function hover(e) {
    const svg = e.target.closest?.("#pdCurve");
    if (!svg || !pts.length) return;
    const x = e.clientX - svg.getBoundingClientRect().left, i = pts.reduce((a, b, n) => Math.abs(b.x - x) < Math.abs(pts[a].x - x) ? n : a, 0);
    svg.querySelectorAll(".pd-bin").forEach((b, n) => b.classList.toggle("at", n === i));
    document.getElementById("pdRead").innerHTML = at(pts[i]);
  }
  function leave() {
    const lit = document.querySelector("#pdCurve .pd-bin.at");
    if (!lit) return;
    lit.classList.remove("at");
    document.getElementById("pdRead").innerHTML = still();
  }
  /* The small curve on Posisi: {html, net, n} of the last 30 days. */
  async function spark(w = 104, h = 34) {
    const d = await getJson("/api/pnl-days?days=30", null, 30000);
    return { net: d.range.netUsd, text: usd(d.range.netUsd), n: d.range.n, html: `<svg width="${w}" height="${h}" viewBox="0 0 ${w} ${h}" aria-hidden="true">${draw(bins(points(d), 26).map(x => ({ ...x, old: false })), w, h, 1, 1, 0).svg}</svg>` };
  }

  /* ---- calendar: one month, Monday first ---- */
  function calendar() {
    const [y, m] = month.split("-").map(Number), by = {};
    for (const t of data.trades) if (t.day.startsWith(month)) (by[t.day] = by[t.day] || []).push(t);
    const nets = Object.fromEntries(Object.entries(by).map(([d, l]) => [d, l.reduce((n, t) => n + t.netUsd, 0)])), list = Object.values(nets);
    const most = Math.max(1, ...list.map(Math.abs)), total = list.reduce((a, b) => a + b, 0);
    const cells = Array((new Date(y, m - 1, 1).getDay() + 6) % 7).fill("<i></i>");
    for (let d = 1; d <= new Date(y, m, 0).getDate(); d++) {
      const key = `${month}-${String(d).padStart(2, "0")}`, v = nets[key], cls = key === data.today ? " today" : "";
      if (v == null) { cells.push(`<div class="pd-day${cls}"><small>${d}</small></div>`); continue; }
      const old = by[key].some(t => t.old), level = Math.abs(v) < 0.005 ? "" : ` ${v > 0 ? "up" : "down"}${Math.abs(v) / most > 0.66 ? 3 : Math.abs(v) / most > 0.25 ? 2 : 1}`;
      cells.push(`<button class="pd-day${level}${old ? " old" : ""}${cls}" data-pd="${key}" aria-pressed="${key === picked}" aria-label="${d} ${MONTHS[m - 1]}, ${old ? "perkiraan " : ""}${usd(v)}, ${by[key].length} posisi"><small>${d}</small><b>${tiny(v)}</b></button>`);
    }
    const first = (data.trades[0] || { day: data.today }).day.slice(0, 7), last = data.today.slice(0, 7);
    return `<div class="pd-month"><button class="btn" data-pd="prev" aria-label="Bulan sebelumnya" ${month <= first ? "disabled" : ""}>‹</button><div><b>${MONTHS[m - 1]} ${y}</b><span>${list.length ? `${usd(total)} · ${list.filter(v => v > 0).length} hari untung, ${list.filter(v => v < 0).length} rugi` : "nggak ada posisi yang ditutup"}</span></div>
      <button class="btn" data-pd="next" aria-label="Bulan berikutnya" ${month >= last ? "disabled" : ""}>›</button></div>
      <div class="pd-grid">${["Sen", "Sel", "Rab", "Kam", "Jum", "Sab", "Min"].map(d => `<span>${d}</span>`).join("")}${cells.join("")}</div>${by[picked] ? trades(by[picked], nets[picked]) : ""}`;
  }
  const trades = (list, sum) => `<div class="pd-list" role="status"><div class="nj-row"><b>${dayName(picked)}</b>${money(sum)}</div><ul class="nj-list">${list.slice().reverse().map(t =>
    `<li class="nj-row"><span>${esc(t.symbol)}<span class="nj-sub">${NAME[t.chain] || esc(t.chain)} · ${new Date(t.t * 1000).toLocaleTimeString("id-ID", { hour: "2-digit", minute: "2-digit" })}${t.old ? " · perkiraan" : ""}</span></span>${money(t.netUsd)}</li>`).join("")}</ul></div>`;

  function best() {
    const b = data.range.best;
    if (!b) return "";
    const one = data.range.netUsd > 0 && b.restUsd <= 0;
    return `<section class="sk-card pd-best"><span>Tanpa ${esc(b.symbol)}<small class="${one ? "warn" : ""}">${one ? "Untungnya cuma dari koin ini" : "Koin terbaik lo"}, ${usd(b.netUsd)}</small></span>${money(b.restUsd)}</section>`;
  }
  function paint() {
    const el = box(), top = hero();
    if (!el || !top) return;
    if (!data) { el.innerHTML = `<p aria-busy="true">Baca kurva dan kalender…</p>`; return; }
    if (data.failed) { el.innerHTML = `<section class="sk-card"><p class="warn">Kurva belum kebaca: ${esc(data.failed)}</p><button class="btn" data-pd="again">Coba lagi</button></section>`; return; }
    const r = data.range, wait = (data.reading || []).map(c => NAME[c] || c);
    const notes = `${data.stale ? `<p class="warn">Gagal diperbarui, ini angka terakhir.</p>` : ""}${wait.length ? `<p class="warn" role="status">Lagi baca riwayat ${esc(wait.join(", "))} dari chain. Angkanya masih bisa berubah.</p>` : ""}`;
    if (!data.trades.length) { el.innerHTML = `${notes}<p>Kurva dan kalender muncul setelah ada posisi yang ditutup.</p>`; return; }
    mood(r.n ? r.netUsd : 0);
    if (r.n) top.innerHTML = `<div id="pdRead">${still()}</div>${curve()}`;
    el.innerHTML = `${notes}${r.oldN ? `<section class="sk-card"><div class="sk-stats"><div><small>Pasti, dari wallet</small>${money(r.bookUsd)}</div><div><small>Perkiraan, riwayat lama</small>${money(r.oldUsd)}</div></div>
        <p class="pd-note"><i class="pd-key"></i>Bin bergaris masih perkiraan, bisa belum termasuk gas dan jual token.</p></section>` : ""}${best()}
      <section class="sk-card" id="pdCal">${calendar()}</section>`;
  }
  document.addEventListener("click", e => {
    const b = e.target.closest("#pnlDays [data-pd]");
    if (!b) return;
    const what = b.dataset.pd;
    if (what === "again") { data = null; paint(); return load(); }
    if (what === "prev" || what === "next") {
      const [y, m] = month.split("-").map(Number), d = new Date(y, m - 1 + (what === "next" ? 1 : -1), 1);
      month = `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, "0")}`;
      picked = null;
    } else picked = picked === what ? null : what;
    document.getElementById("pdCal").innerHTML = calendar();
    const again = document.querySelector(`#pdCal [data-pd="${what}"]`);
    if (again && !again.disabled) again.focus({ preventScroll: true });
  });
  document.addEventListener("pointermove", hover);
  document.addEventListener("pointerdown", hover);
  document.addEventListener("pointerout", e => { if (e.pointerType === "mouse" && e.target.closest?.("#pdCurve") && !e.relatedTarget?.closest?.("#pdCurve")) leave(); });
  addEventListener("resize", () => { if (data && data.trades && hero() && hero().clientWidth && Math.max(260, hero().closest(".sk-hero").clientWidth) !== width) paint(); });
  return { paint, spark, show(d) { days = d; paint(); load(); } };
})();

/* The phone's own screens (up to 760 px): "Posisi lo" with every chain in one list, and "Catatan".
   Everything a card can do still runs through the position card and the confirmation in app.js. */
window.Phone = (function () {
  const CHAINS = [["elysium", "Elysium"], ["rh", "Robinhood"], ["solana", "Solana"], ["bnb", "BNB"], ["ink", "Ink"], ["xlayer", "X Layer"]];
  const NAME = Object.fromEntries(CHAINS), THEN = "lpterm.then";
  const data = {}, el = id => document.getElementById(id);
  let timer = null, view = "", loading = false, earned = null, earnedAt = 0;

  async function load() {
    if (loading || document.hidden) return;
    loading = true;
    await Promise.all(CHAINS.map(async ([c]) => {
      try {
        const pf = await getJson(`/api/portfolio?chain=${c}`, null, 120000);
        if (Array.isArray(pf.rows)) pf.rows = pf.rows.map(safePfRow);
        data[c] = pf.error && data[c]?.rows?.length ? { ...data[c], failed: pf.error } : pf;
      } catch (e) { data[c] = { ...(data[c] || { rows: [] }), failed: e.message }; }
      paint();
    }));
    loading = false;
    paint();
  }
  const dollars = v => Number.isFinite(toNum(v)) ? `${v < 0 ? "-" : ""}$${Math.abs(v).toLocaleString("id-ID", { maximumFractionDigits: Math.abs(v) < 100 ? 2 : 0 })}` : "—";
  const signed = v => (v > 0 ? "+" : "") + dollars(v);
  // What needs the owner first: a stop that does not work, then out of range, then the biggest position.
  function rank(x) {
    const a = x.rule;
    return a.trouble?.hit ? 0 : a.trouble || a.status === "failed" || a.status === "attention" ? 1 : ["above", "below"].includes(x.p.state) ? 2 : 3;
  }
  const where = p => p.state === "in" ? "dalam range" : p.state === "gap" ? "di celah range" : p.state === "above" ? "di atas range" : p.state === "below" ? "di bawah range" : "range belum kebaca";
  function bar(p) {
    const d = rangeData(p);
    if (!d) return "";
    const lim = v => Number.isFinite(toNum(v)) ? Number(toNum(v).toPrecision(4)).toLocaleString("en-US", { maximumSignificantDigits: 4 }) : "";
    // What the position is made of, as bins: under the price it holds the quote coin, above it the token.
    const N = 30, now = Math.min(98.5, Math.max(1.5, 20 + d.ratio * 60));
    const row = Array.from({ length: N }, (_, i) => { const x = (i + .5) / N * 100; return `<i${x > 20 && x < 80 ? ` class="${x < now ? "q" : "t"}"` : ""}></i>`; }).join("");
    return `<div class="ph-bar" role="img" aria-label="${esc(where(p))}, ${d.distance.toFixed(1)}% ke batas terdekat">${row}<u style="left:${now.toFixed(1)}%"></u></div><div class="ph-range"><span>${lim(p.rangeMin)}</span><span>${where(p)}</span><span>${lim(p.rangeMax)}</span></div>`;
  }
  async function earnings() {
    if (Date.now() - earnedAt < 60000) return;
    earnedAt = Date.now();
    try { earned = await window.PnlDays.spark(); paint(); } catch (e) { earnedAt = 0; }
  }
  function card({ c, p, pf, rule }) {
    const watch = stopWatch(p, rule, (pf.auto || {}).global || {}, pf.autoCheckSec || 60);
    return `<article class="ph-card ${rule.trouble ? "bad" : ""}" data-c="${c}" data-id="${esc(p.id)}">
      <button class="ph-open" data-do="open"><span class="ph-coin" aria-hidden="true">${esc(String(p.symbol || "?").slice(0, 2).toUpperCase())}</span>
        <span class="ph-name"><b>${esc(p.symbol)}</b> <i>/ ${esc(p.quoteSymbol)}${p.ofPool > 1 ? ` #${p.nth}` : ""}</i><span class="ph-sub">${NAME[c]} · ${dollars(p.valueUsd)} · fee ${dollars(p.feesUsd)}${p.staked ? " (di-stake)" : ""}</span></span>
        <span class="ph-pnl ${cls(p.pnlPct)}">${fmtPct(p.pnlPct, 1, true)}<small>${signed(p.pnlUsd)}</small></span></button>
      ${bar(p) || `<div class="ph-range plain"><span>${where(p)}</span></div>`}${watch || `<div class="stopline off"><b>Tanpa stop loss.</b> Pasang lewat Atur.</div>`}${alertWatch(rule, (pf.auto || {}).global || {}) ? `<div class="ph-bell">${alertWatch(rule, (pf.auto || {}).global || {})}</div>` : ""}
      <div class="ph-btns"><button class="btn" data-do="auto">Atur</button><button class="btn danger" data-do="swap">Tutup + jual</button></div></article>`;
  }
  function paint() {
    if (view === "notes") return paintNotes();
    const box = el("viewHome");
    if (view !== "home" || !box) return;
    const got = CHAINS.filter(([c]) => data[c]), all = [];
    for (const [c] of got) for (const p of data[c].rows || []) all.push({ c, p, pf: data[c], rule: (data[c].auto?.rules || {})[p.id] || {} });
    all.sort((a, b) => rank(a) - rank(b) || (b.p.valueUsd || 0) - (a.p.valueUsd || 0));
    const sum = k => got.reduce((n, [c]) => n + (Number(data[c][k]) || 0), 0), value = all.reduce((n, x) => n + (Number(x.p.valueUsd) || 0), 0);
    const pnl = sum("pnlUsd"), put = all.reduce((n, x) => n + (Number(x.p.depositUsd) || 0), 0);
    const bad = got.filter(([c]) => data[c].failed || data[c].error || data[c].partial || data[c].degraded), wait = CHAINS.length - got.length;
    box.innerHTML = `<header class="sk-hero ${pnl > 0 ? "up" : pnl < 0 ? "down" : ""}"><div class="sk-head"><h1><svg class="sk-mark" viewBox="0 0 24 20" aria-hidden="true"><rect y="12" width="4" height="8" rx="1"/><rect x="5" y="6" width="4" height="14" rx="1"/><rect x="10" width="4" height="20" rx="1"/><rect x="15" y="4" width="4" height="16" rx="1"/><rect x="20" y="10" width="4" height="10" rx="1"/></svg>Posisi lo${all.length ? ` <span class="sk-chip">${all.length}</span>` : ""}</h1><button class="btn sk-round ${loading ? "spin" : ""}" data-do="reload" aria-label="${loading ? "Lagi baca" : "Muat ulang"}"><svg class="sk-ic" viewBox="0 0 24 24" aria-hidden="true"><path d="M20 11a8 8 0 0 0-14.3-4L3 9.5M3 4v5.5h5.5M4 13a8 8 0 0 0 14.3 4l2.7-2.5M21 20v-5.5h-5.5"/></svg></button></div>
        <div class="sk-lab">PnL posisi terbuka${put > 0 ? `, ${fmtPct(pnl / put * 100, 1, true).replace(/<[^>]*>/g, "")} dari modal` : ""}</div><div class="sk-num">${signed(pnl)}</div>
        <div class="sk-stats"><div><small>Nilai</small><b>${dollars(value)}</b></div><div><small>Fee</small><b>${dollars(sum("feesUsd"))}</b></div></div></header>
      ${bad.length ? `<p class="ph-note warn">${bad.map(([c, n]) => n).join(", ")} belum kebaca penuh, angkanya bisa kurang. Dicoba lagi sendiri.</p>` : ""}
      ${all.map(card).join("")}
      ${earned && earned.n ? `<button class="sk-card sk-link" data-do="notes"><span><small>Untung bersih 30 hari</small><b class="${cls(earned.net)}">${earned.text}</b></span>${earned.html}<small>Kalender ›</small></button>` : ""}
      ${wait ? `<p class="ph-note">Baca ${wait} chain lagi…</p>` : !all.length && !bad.length ? `<div class="empty">Belum ada posisi terbuka di semua chain.<br><button class="btn go" data-do="pools">Cari pool</button></div>` : ""}`;
  }
  function paintNotes() {
    const box = el("viewNotes");
    if (!box.firstChild) box.innerHTML = `<div id="notesMain"></div>
      <section class="ph-tools"><h2>Alat</h2><div>
        <button class="btn" data-click="reviewBtn">Review</button><button class="btn" data-click="riskBtn">Risiko</button><button class="btn" data-click="walletsBtn">Wallet lain</button>
        <button class="btn" data-click="swapBtn">Swap</button><button class="btn" data-click="cleanupBtn">Cleanup</button><button class="btn" data-do="activity">Aktivitas</button><button class="btn" data-openalerts>Alert pool <span data-alertcount class="hidden"></span></button>
        <button class="btn" data-do="auto-settings">Batas auto</button><button class="btn" data-click="setBtn">Setelan</button><button class="btn" data-click="bellBtn">Notif browser</button>
        <button class="btn" data-click="keyBtn">Trading wallet</button><button class="btn" data-do="unit">Ganti $ / koin</button></div></section>`;
    window.NetJournal.show(el("notesMain"));
  }
  function setMore(open) {
    const on = !!open;
    document.body.classList.toggle("pos-more", on);
    const b = el("pfMoreBtn");
    if (b) b.setAttribute("aria-expanded", String(on));
  }
  function setFocus(on) {
    const one = !!on && narrow();
    document.body.classList.toggle("pos-one", one);
    if (!one) setMore(false);
    el("pfMoreBtn")?.classList.toggle("hidden", !one);
    const ch = el("posChain");
    if (ch) {
      ch.classList.toggle("hidden", !one);
      const lbl = ch.querySelector("b");
      if (lbl) lbl.textContent = NAME[chainId()] || chainId();
    }
  }
  // The card of one position, on its own chain. Another chain needs a reload; what was tapped waits for that, a minute at most.
  function go(c, id, act) {
    if (c !== chainId()) {
      try { localStorage.setItem(THEN, JSON.stringify({ c, id, act, at: Date.now() })); } catch (e) {}
      return window.__lpSwitchChain(c);
    }
    desk.filter = "all";
    api.picked = id;
    setFocus(true);
    setView("portfolio");
    const run = () => {
      api.picked = id;
      setFocus(true);
      renderPortfolio();
      const p = rowOf(id);
      if (!p) {
        api.picked = null;
        setFocus(false);
        renderPortfolio();
        return toast("Posisi ini nggak kebaca lagi, mungkin sudah ketutup.");
      }
      scrollTo(0, 0);
      if (act === "swap") swapPos(p);
      if (act === "auto") openAuto(p);
    };
    if (state.pf && rowOf(id)) run(); else loadPortfolio().then(run);
  }
  function resume() {
    let t = null;
    try { t = JSON.parse(localStorage.getItem(THEN) || "null"); localStorage.removeItem(THEN); } catch (e) {}
    if (t && narrow() && t.c === chainId() && Date.now() - t.at < 60000) go(t.c, t.id, t.act);
  }
  function show(v) {
    view = v;
    clearInterval(timer);
    if (v !== "portfolio") {
      api.picked = null;
      setFocus(false);
    } else {
      setFocus(!!api.picked);
    }
    if (v !== "home" && v !== "notes") return;
    paint();
    if (v === "home") { load(); earnings(); timer = setInterval(load, 30000); }
  }
  document.addEventListener("click", e => {
    const b = e.target.closest("#viewHome [data-do], #viewNotes [data-do], #viewNotes [data-click]");
    if (!b) return;
    if (b.dataset.click) return el(b.dataset.click).click();
    const what = b.dataset.do, at = b.closest("[data-id]");
    if (at) return go(at.dataset.c, at.dataset.id, what);
    if (what === "reload") return load().then(paint);
    if (what === "notes") { scrollTo(0, 0); return setView("notes"); }
    if (what === "pools") return setView("pools");
    if (what === "activity") { activity.open = true; return activity.paint(); }
    if (what === "unit") return setUnit(state.unit === "usd" ? "eth" : "usd");
    if (what === "auto-settings") return state.pf ? openAutoSettings() : toast("Portfolio belum kebaca, coba lagi sebentar.");
  });
  el("backHome").onclick = () => { api.picked = null; setFocus(false); setView("home"); scrollTo(0, 0); };
  if (el("pfMoreBtn")) el("pfMoreBtn").onclick = () => setMore(!document.body.classList.contains("pos-more"));
  el("rangeFilter")?.addEventListener("click", e => {
    if (!e.target.closest("button") || !document.body.classList.contains("pos-one")) return;
    api.picked = null;
    setFocus(false);
    renderPortfolio();
  });
  el("filtBtn").onclick = () => el("filtBtn").setAttribute("aria-expanded", String(document.body.classList.toggle("filt")));
  matchMedia("(max-width: 760px)").addEventListener("change", e => {
    if (!e.matches) {
      setFocus(false);
      if (view === "home") setView("portfolio");
    } else if (view === "portfolio" && api.picked) {
      setFocus(true);
    }
  });
  const api = { show, resume, paint, syncFocus: () => setFocus(!!api.picked), picked: null };
  return api;
})();

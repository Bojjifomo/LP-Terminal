/* The phone's own screens (up to 760 px): "Posisi lo" with every chain in one list, and "Catatan".
   Everything a card can do still runs through the position card and the confirmation in app.js. */
window.Phone = (function () {
  const CHAINS = [["elysium", "Elysium"], ["rh", "Robinhood"], ["solana", "Solana"], ["bnb", "BNB"], ["ink", "Ink"]];
  const NAME = Object.fromEntries(CHAINS), THEN = "lpterm.then";
  const data = {}, el = id => document.getElementById(id);
  let timer = null, view = "", loading = false;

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
    return `<div class="ph-bar" role="img" aria-label="${esc(where(p))}, ${d.distance.toFixed(1)}% ke batas terdekat"><i></i><u style="left:${Math.min(97, Math.max(1, 20 + d.ratio * 60)).toFixed(1)}%"></u></div>`;
  }
  function card({ c, p, pf, rule }) {
    const watch = stopWatch(p, rule, (pf.auto || {}).global || {}, pf.autoCheckSec || 60);
    return `<article class="ph-card ${rule.trouble ? "bad" : ""}" data-c="${c}" data-id="${esc(p.id)}">
      <button class="ph-open" data-do="open"><span class="ph-row"><b>${esc(p.symbol)} / ${esc(p.quoteSymbol)}${p.ofPool > 1 ? ` #${p.nth}` : ""}</b><b class="${cls(p.pnlPct)}">${fmtPct(p.pnlPct, 1, true)}</b></span>
        <span class="ph-sub">${NAME[c]} · ${dollars(p.valueUsd)} · ${where(p)} · fee ${dollars(p.feesUsd)}</span></button>
      ${bar(p)}${watch || `<div class="stopline off"><b>Tanpa stop loss.</b> Pasang lewat Atur.</div>`}
      <div class="ph-btns"><button class="btn danger" data-do="swap">Tutup + jual</button><button class="btn" data-do="auto">Atur</button></div></article>`;
  }
  function paint() {
    if (view === "notes") return paintNotes();
    const box = el("viewHome");
    if (view !== "home" || !box) return;
    const got = CHAINS.filter(([c]) => data[c]), all = [];
    for (const [c] of got) for (const p of data[c].rows || []) all.push({ c, p, pf: data[c], rule: (data[c].auto?.rules || {})[p.id] || {} });
    all.sort((a, b) => rank(a) - rank(b) || (b.p.valueUsd || 0) - (a.p.valueUsd || 0));
    const sum = k => got.reduce((n, [c]) => n + (Number(data[c][k]) || 0), 0), value = all.reduce((n, x) => n + (Number(x.p.valueUsd) || 0), 0);
    const bad = got.filter(([c]) => data[c].failed || data[c].error || data[c].partial || data[c].degraded), wait = CHAINS.length - got.length;
    box.innerHTML = `<header class="ph-top"><h1>Posisi lo</h1><button class="btn" data-do="reload">${loading ? "Baca…" : "Muat ulang"}</button></header>
      <div class="ph-sum"><div><small>Nilai</small><b>${dollars(value)}</b></div><div><small>PnL</small><b class="${cls(sum("pnlUsd"))}">${signed(sum("pnlUsd"))}</b></div><div><small>Fee</small><b>${dollars(sum("feesUsd"))}</b></div></div>
      ${bad.length ? `<p class="ph-note warn">${bad.map(([c, n]) => n).join(", ")} belum kebaca penuh, angkanya bisa kurang. Dicoba lagi sendiri.</p>` : ""}
      ${all.map(card).join("")}
      ${wait ? `<p class="ph-note">Baca ${wait} chain lagi…</p>` : !all.length && !bad.length ? `<div class="empty">Belum ada posisi terbuka di semua chain.<br><button class="btn go" data-do="pools">Cari pool</button></div>` : ""}`;
  }
  function paintNotes() {
    const box = el("viewNotes");
    if (!box.firstChild) box.innerHTML = `<header class="ph-top"><h1>Catatan</h1></header><div id="notesMain"></div>
      <section class="ph-tools"><h2>Alat</h2><div>
        <button class="btn" data-click="reviewBtn">Review</button><button class="btn" data-click="riskBtn">Risiko</button><button class="btn" data-click="walletsBtn">Wallet lain</button>
        <button class="btn" data-click="swapBtn">Swap</button><button class="btn" data-click="cleanupBtn">Cleanup</button><button class="btn" data-do="activity">Aktivitas</button>
        <button class="btn" data-do="auto-settings">Batas auto</button><button class="btn" data-click="setBtn">Setelan</button><button class="btn" data-click="bellBtn">Notif browser</button>
        <button class="btn" data-click="keyBtn">Trading wallet</button><button class="btn" data-do="unit">Ganti $ / koin</button></div></section>`;
    const rows = CHAINS.flatMap(([c]) => (data[c]?.closed || []).map(r => ({ ...r, c }))).sort((a, b) => b.ts - a.ts);
    if (window.NetJournal) return window.NetJournal.show(el("notesMain"));
    el("notesMain").innerHTML = rows.length ? `<ul class="ph-list">${rows.map(r => `<li><b>${esc(r.symbol)}</b> <span class="muted">${NAME[r.c]}</span></li>`).join("")}</ul>` : `<p class="ph-note">Belum ada yang ditutup dalam sehari terakhir.</p>`;
  }
  // The card of one position, on its own chain. Another chain needs a reload; what was tapped waits for that, a minute at most.
  function go(c, id, act) {
    if (c !== chainId()) {
      try { localStorage.setItem(THEN, JSON.stringify({ c, id, act, at: Date.now() })); } catch (e) {}
      return window.__lpSwitchChain(c);
    }
    desk.filter = "all";
    setView("portfolio");
    const run = () => {
      api.picked = id;
      renderPortfolio();
      const at = [...document.querySelectorAll("#pfCards [data-act=close]")].find(b => b.dataset.id === id)?.closest(".lcard"), p = rowOf(id);
      if (!p) return toast("Posisi ini nggak kebaca lagi, mungkin sudah ketutup.");
      at?.scrollIntoView({ block: "start" });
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
    if (v !== "home" && v !== "notes") return;
    paint();
    if (v === "home") { load(); timer = setInterval(load, 30000); }
  }
  document.addEventListener("click", e => {
    const b = e.target.closest("#viewHome [data-do], #viewNotes [data-do], #viewNotes [data-click]");
    if (!b) return;
    if (b.dataset.click) return el(b.dataset.click).click();
    const what = b.dataset.do, at = b.closest("[data-id]");
    if (at) return go(at.dataset.c, at.dataset.id, what);
    if (what === "reload") return load().then(paint);
    if (what === "pools") return setView("pools");
    if (what === "activity") { activity.open = true; return activity.paint(); }
    if (what === "unit") return setUnit(state.unit === "usd" ? "eth" : "usd");
    if (what === "auto-settings") return state.pf ? openAutoSettings() : toast("Portfolio belum kebaca, coba lagi sebentar.");
  });
  el("backHome").onclick = () => { setView("home"); scrollTo(0, 0); };
  el("filtBtn").onclick = () => el("filtBtn").setAttribute("aria-expanded", String(document.body.classList.toggle("filt")));
  matchMedia("(max-width: 760px)").addEventListener("change", e => { if (!e.matches && view === "home") setView("portfolio"); });
  const api = { show, resume, paint, picked: null };
  return api;
})();

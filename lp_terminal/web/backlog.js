// Backlog: what the terminal did today, ready to hand to Claude when something breaks.
// Loaded first, so it also hears an error in any later script. It only watches: a failure here stays here.
window.Backlog = (function () {
  "use strict";
  const crumbs = [], sent = new Map(), later = [];
  let data = null, failed = "", saved = null, box = null;
  const $b = s => box.querySelector(s);
  const safe = t => String(t ?? "").replace(/[&<>"']/g, c => `&#${c.charCodeAt(0)};`);
  const clock = t => new Date(t * 1000).toLocaleTimeString("id-ID", { hour: "2-digit", minute: "2-digit", second: "2-digit" }).replaceAll(".", ":");
  const chain = () => window.__lpChain || "";
  const crumb = t => { crumbs.push(`${clock(Date.now() / 1000)} ${String(t).slice(0, 130)}`); if (crumbs.length > 25) crumbs.shift(); };
  const pure = window.fetch.bind(window);

  async function api(path, body) {
    const c = chain(), url = "/api/backlog" + path + (c ? (path.includes("?") ? "&" : "?") + "chain=" + encodeURIComponent(c) : "");
    const r = await pure(url, body && { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body) });
    const j = await r.json();
    if (!r.ok) throw new Error(j.error || "server jawab " + r.status);
    return j;
  }

  // ---------- listening ----------
  function flush() {
    while (later.length) {
      const e = later.shift();
      api("/client", e).catch(() => {});
    }
  }
  function report(message, detail) {
    message = String(message || "error tanpa pesan");
    if (/dibatal/i.test(message)) return;                        // the user pressed cancel
    const now = Date.now();
    if (now - (sent.get(message) || 0) < 60000) return;
    sent.set(message, now);
    if (later.length < 10) later.push({ message, detail: `${detail || ""}\n${navigator.userAgent}\nlayar ${innerWidth}x${innerHeight}`, crumbs: [...crumbs] });
    setTimeout(flush, 0);
  }
  window.addEventListener("error", e => { if (e.message) report(e.message, (e.error && e.error.stack) || `${e.filename}:${e.lineno}`); });
  window.addEventListener("unhandledrejection", e => report((e.reason && e.reason.message) || e.reason, e.reason && e.reason.stack));
  document.addEventListener("click", e => {
    const t = e.target.closest && e.target.closest("button,a,summary,[data-pool]");
    if (t && !(box && box.contains(t))) crumb("klik " + (t.textContent || t.id || t.tagName).trim().replace(/\s+/g, " ").slice(0, 60));
  }, true);
  // The server logs its own failures. What it can't see is a request that never got an answer.
  let down = 0, slow = false, lost = "", beat = Date.now(), froze = 0;
  // Two seconds between beats. A long gap means the browser itself stood still (sleep, covered window), so its timers ran late.
  const pulse = () => { const now = Date.now(); if (now - beat > 7000) froze = now; beat = now; };
  setInterval(pulse, 2000);
  window.fetch = async function (url, opt) {
    const path = String((url && url.url) || url).split("?")[0], t = Date.now(), away = document.hidden;
    try {
      const r = await pure(url, opt);
      if (!r.ok) crumb(`${path} jawab ${r.status}`);
      if (down) {                                                 // one lost request is just a phone waking up
        if (slow || down > 2) report(slow ? "Server kelamaan jawab" : "Koneksi ke server sempat putus", `${down} permintaan gagal, terakhir ${lost}`);
        down = 0; slow = false;
      }
      return r;
    } catch (e) {
      const sec = ((Date.now() - t) / 1000).toFixed(1);
      pulse();
      if (away || document.hidden || froze >= t || sec > 180) crumb(`${path} putus waktu browser tidur, ${sec} detik`);   // the browser froze, not the server
      else if (path.startsWith("/api/")) { down++; slow = slow || e.name === "AbortError"; lost = `${path} setelah ${sec} detik (${e.name})`; crumb(`${path} nggak dijawab, ${sec} detik`); }
      throw e;
    }
  };

  // ---------- view ----------
  function build() {
    box = document.createElement("dialog");
    box.id = "backlog";
    box.setAttribute("aria-labelledby", "blTitle");
    box.innerHTML = `<div class="opTitle"><h2 id="blTitle">Backlog hari ini</h2><button data-b="close">Tutup</button></div>
      <p>Ada error? Salin laporannya, terus kirim ke Claude. Catatan ini kehapus sendiri tiap jam 00:00.</p>
      <label>Apa yang salah? (boleh kosong)<textarea id="blNote" rows="2" maxlength="2000" placeholder="Contoh: re-entry macet habis close"></textarea></label>
      <div class="bl-acts"><button class="bl-main" data-b="copy">Salin laporan</button><button data-b="file">Download file</button></div>
      <p id="blMsg" role="status"></p>
      <div id="blManual" hidden><label>Browser nggak kasih izin salin otomatis. Pilih semua teks ini, lalu salin.<textarea id="blText" rows="6" readonly></textarea></label></div>
      <div id="blList"></div>
      <p>Isinya termasuk alamat wallet dan jumlah transaksi. Private key, API key, dan PIN disembunyikan.</p>
      <div class="bl-acts"><button data-b="clear">Hapus semua sekarang</button></div>`;
    document.body.appendChild(box);
    box.addEventListener("click", e => {
      if (e.target === box) return box.close();
      const b = e.target.closest("[data-b]");
      if (b) act(b.dataset.b, b);
    });
    box.addEventListener("toggle", e => { if (e.target.matches("details[data-id]") && e.target.open) detail(e.target); }, true);
    box.addEventListener("keydown", e => e.stopPropagation());     // app.js has one-key shortcuts
  }
  const say = (t, bad) => { const m = $b("#blMsg"); m.textContent = t; m.className = bad ? "bl-err" : ""; };
  const WORD = { done: "berhasil", simulated: "simulasi", noop: "nggak ada yang perlu dikerjain", refused: "ditolak sebelum kirim", failed: "gagal", running: "masih jalan" };

  function row(id, t, title, right, sub, bad) {
    return `<details data-id="${safe(id)}"><summary><time>${clock(t)}</time><b>${safe(title)}</b><span class="bl-n">${safe(right)}</span>${sub ? `<small class="${bad ? "bl-err" : ""}">${safe(sub)}</small>` : ""}</summary><div class="bl-body"></div></details>`;
  }
  const opRow = o => row(o.id, o.start, `[${o.chain}] ${o.action} ${o.symbol}`, `${o.sec} dtk`,
    [WORD[o.status] || o.status, o.practice && "practice", o.auto && "auto", o.error, o.slow && o.slow.sec >= 10 && `nunggu ${o.slow.sec} detik setelah "${o.slow.after}"`].filter(Boolean).join(" · "), o.status === "failed");
  const errRow = e => row(e.id, e.last, `${e.chain ? `[${e.chain}] ` : ""}${e.source}`, `${e.count}x`, e.msg, true);

  function badge() {
    const b = document.getElementById("backlogBtn"), n = data ? data.problems : 0;
    if (!b) return;
    b.textContent = n ? `Backlog · ${n}` : "Backlog";
    b.classList.toggle("bad", n > 0);
  }
  function paint() {
    badge();
    if (!box || !box.open) return;
    const el = $b("#blList");
    if (el.querySelector("details[open]")) return;                 // don't close what is being read
    if (failed) { el.innerHTML = `<p class="bl-err">Backlog gagal dibaca: ${safe(failed)}</p><button data-b="retry">Coba lagi</button>`; return; }
    if (!data) { el.innerHTML = `<p aria-busy="true">Membaca catatan hari ini…</p>`; return; }
    const bad = data.ops.filter(o => ["failed", "refused", "running"].includes(o.status)), good = data.ops.filter(o => !bad.includes(o));
    const part = (title, html) => html ? `<h3>${title}</h3>${html}` : "";
    el.innerHTML = part("Catatan", data.notes.map(n => `<p>${clock(n.t)} · ${safe(n.text)}</p>`).join(""))
      + part("Aksi bermasalah", bad.map(opRow).join("")) + part("Error lain", data.errors.map(errRow).join("")) + part("Aksi lancar", good.map(opRow).join(""))
      || `<p>Belum ada aksi atau error hari ini.</p>`;
  }
  async function load() {
    try { data = await api(""); failed = ""; } catch (e) { failed = e.message; }
    paint();
  }
  async function detail(d) {
    const body = d.querySelector(".bl-body");
    body.innerHTML = `<p aria-busy="true">Membaca detail…</p>`;
    try {
      const text = (await api("/report?id=" + encodeURIComponent(d.dataset.id))).text;
      body.innerHTML = `<pre tabindex="0"></pre><div class="bl-acts"><button data-b="one">Salin bagian ini</button></div>`;
      body.firstChild.textContent = text;
    } catch (e) { body.innerHTML = `<p class="bl-err">${safe(e.message)}</p>`; }
  }

  // ---------- handing it over ----------
  async function put(text) {
    $b("#blManual").hidden = true;
    try { await navigator.clipboard.writeText(text); }
    catch {                                                       // plain http on a phone has no clipboard API
      const t = $b("#blText");
      $b("#blManual").hidden = false;
      t.value = text;
      t.focus();
      t.select();
      let ok = false;
      try { ok = document.execCommand("copy"); } catch {}
      if (!ok) return say("Belum kesalin. Salin manual dari kotak di bawah.", true);
      $b("#blManual").hidden = true;
    }
    say("Laporan kesalin. Tinggal tempel ke Claude.");
  }
  async function full() {
    const text = $b("#blNote").value.trim();
    if (text && text !== saved) { await api("/note", { text, crumbs }); saved = text; }
    const out = (await api("/report")).text;
    load();
    return out;
  }
  async function act(what, b) {
    if (what === "close") return box.close();
    if (what === "retry") { failed = ""; data = null; paint(); return load(); }
    if (what === "clear" && !confirm("Hapus semua catatan backlog hari ini? Journal dan posisi nggak ikut kehapus.")) return;
    b.disabled = true;
    try {
      if (what === "one") await put(b.closest(".bl-body").querySelector("pre").textContent);
      if (what === "copy") { say("Menyiapkan laporan…"); await put(await full()); }
      if (what === "file") {
        const a = document.createElement("a");
        a.href = URL.createObjectURL(new Blob([await full()], { type: "text/markdown" }));
        a.download = `backlog-${data ? data.day : "hari-ini"}.md`;
        a.click();
        setTimeout(() => URL.revokeObjectURL(a.href), 60000);
        say("File laporan didownload.");
      }
      if (what === "clear") {
        data = await api("/clear", {});
        saved = null;
        $b("#blList").innerHTML = "";
        $b("#blNote").value = "";
        say("Backlog dikosongkan.");
        paint();
      }
    } catch (e) { say("Gagal: " + e.message, true); }
    b.disabled = false;
  }
  function open() {
    if (!box) build();
    if (!box.open) { say(""); $b("#blManual").hidden = true; box.showModal(); }
    paint();
    load();
  }

  document.addEventListener("click", e => { if (e.target.closest && e.target.closest("[data-backlog]")) open(); });
  document.addEventListener("DOMContentLoaded", () => {
    setTimeout(load, 3000);
    setInterval(() => { if (!document.hidden) load(); }, 30000);
  });
  return { open, crumb };
})();

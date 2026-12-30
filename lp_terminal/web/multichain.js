/* Multi-chain bridge for LP Terminal (Elysium · RH · Solana DLMM · BNB · Ink · X Layer).
 * Loaded before app.js so every /api/* request carries the active chain without pruning any UI feature. */
(function () {
  const VALID = ["elysium", "rh", "solana", "bnb", "ink", "xlayer"];
  const META = {
    elysium: { name: "Elysium", native: "HYPE", unitBtn: "H HYPE", defaultUnit: "usd", quotes: ["USDC", "HYPE"], tight: true, hasDexFilter: true, dexDesc: "USDC/HYPE v3+v4" },
    rh: { name: "Robinhood", native: "ETH", unitBtn: "Ξ ETH", defaultUnit: "usd", quotes: ["USDG", "ETH"], tight: true, hasDexFilter: true, dexDesc: "USDG/ETH v3+v4" },
    solana: { name: "Solana", native: "SOL", unitBtn: "◎ SOL", defaultUnit: "usd", quotes: ["SOL", "USDC"], tight: false, hasDexFilter: false, dexDesc: "Meteora DLMM" },
    bnb: { name: "BNB Chain", native: "BNB", unitBtn: "◈ BNB", defaultUnit: "usd", quotes: ["USDT"], tight: true, hasDexFilter: true, dexDesc: "PancakeSwap/Uniswap v3+v4 USDT" },
    ink: { name: "Ink", native: "ETH", unitBtn: "Ξ ETH", defaultUnit: "usd", quotes: ["ETH", "WETH", "USDT0", "USDC", "USDG"], tight: true, hasDexFilter: true, dexDesc: "Uniswap v4/v3 + Aero/Velo Slipstream" },
    xlayer: { name: "X Layer", native: "OKB", unitBtn: "✕ OKB", defaultUnit: "usd", quotes: ["OKB", "WOKB", "USDT0", "USDC", "USDG"], tight: true, hasDexFilter: true, dexDesc: "Uniswap v4/v3" },
  };
  let chain = "elysium";
  try {
    const saved = localStorage.getItem("lpterm.chain");
    if (VALID.includes(saved)) chain = saved;
  } catch (e) {}
  window.__lpChain = chain;
  window.__lpChainMeta = META[chain] || META.elysium;
  document.documentElement.dataset.chain = chain;

  // Attach ?chain=<active> and X-LP-Chain header to every /api/* fetch call
  const origFetch = window.fetch.bind(window);
  window.fetch = function (input, init) {
    let url = typeof input === "string" ? input : (input && input.url) || "";
    if (new URL(url,location.href).origin!==location.origin) return Promise.reject(Error("External requests disabled"));
    if (url.startsWith("/api/")) {
      const sep = url.includes("?") ? "&" : "?";
      if (!/[?&]chain=/.test(url)) url = url + sep + "chain=" + encodeURIComponent(window.__lpChain);
      init = Object.assign({}, init);
      init.headers = Object.assign({}, init.headers || {}, { "X-LP-Chain": new URL(url,location.href).searchParams.get("chain") || window.__lpChain });
      input = url;
    }
    return origFetch(input, init);
  };

  function applyChrome() {
    document.documentElement.dataset.chain = chain;
    const m = META[chain] || META.elysium;
    document.querySelectorAll("#chainSwitch button").forEach(b => {
      b.classList.toggle("on", b.dataset.c === chain);
      b.setAttribute("aria-pressed",String(b.dataset.c===chain));
      b.onclick = () => switchChain(b.dataset.c);
    });
    const stEth = document.getElementById("stEth");
    if (stEth) stEth.innerHTML = m.native + " <b>--</b>";
    const unitBtn = document.querySelector('#unit button[data-u="eth"]');
    if (unitBtn) unitBtn.textContent = m.unitBtn;
    const tabTight = document.getElementById("tabTight");
    if (tabTight) tabTight.classList.toggle("hidden", !m.tight);
    const dexSel = document.getElementById("dex");
    if (dexSel && dexSel.closest("label")) {
      dexSel.closest("label").classList.toggle("hidden", !m.hasDexFilter);
    }
    const qSel = document.getElementById("quote");
    if (qSel) {
      qSel.innerHTML = `<option value="">semua</option>` + m.quotes.map(q => `<option value="${q}">${q}</option>`).join("");
    }
  }

  function switchChain(next) {
    if (!VALID.includes(next) || next === chain) return;
    try { localStorage.setItem("lpterm.chain", next); } catch (e) {}
    location.reload();
  }
  window.__lpSwitchChain = switchChain;

  document.addEventListener("DOMContentLoaded", applyChrome);
  document.addEventListener("keydown", e => {
    if (document.querySelector("dialog[open]")) return;
    if (e.key === "Escape") {
      if (typeof window.closeModal === "function") window.closeModal();
      return;
    }
    if (e.target && /INPUT|SELECT|TEXTAREA/.test(e.target.tagName)) return;
    if (e.key === "/") {
      const q = document.getElementById("q");
      if (q) { e.preventDefault(); q.focus(); q.select(); }
      return;
    }
    if (e.key === "1") switchChain("elysium");
    if (e.key === "2") switchChain("rh");
    if (e.key === "3") switchChain("solana");
    if (e.key === "4") switchChain("bnb");
    if (e.key === "5") switchChain("ink");
    if (e.key === "6") switchChain("xlayer");
  });
})();

"""Token narrative + rugpull safety research from public sources only. No AI and no API key.

Combines market microstructure (DexScreener / GeckoTerminal), contract & holder security
(RugCheck on Solana, GoPlus on supported EVM chains, GeckoTerminal token info across all
6 chains), copycat/twin-ticker detection, and recent news (Google News RSS).

Facts and risk signals only — never opens, blocks, or alters any trade or risk limit.
Cached 6 hours per chain and token (bypassed when force=True).
"""
from __future__ import annotations

import json
import re
import time
import urllib.parse
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
from email.utils import parsedate_to_datetime
from pathlib import Path
from xml.etree import ElementTree

from ..adapters.base import http_json, ssl_context
from .chains import CHAINS

DEX = "https://api.dexscreener.com"
GECKO = "https://api.geckoterminal.com/api/v2"
RUGCHECK = "https://api.rugcheck.xyz/v1"
GOPLUS = "https://api.gopluslabs.io/api/v1"
NEWS_DAYS = 14
SCHEMA_VERSION = 2

GT_NETWORKS = {
    "elysium": "elysium",
    "rh": "robinhood",
    "solana": "solana",
    "bnb": "bsc",
    "ink": "ink",
    "xlayer": "x-layer",
}
GOPLUS_CHAINS = {
    "bnb": "56",
    "xlayer": "196",
    "ink": "57073",
}
BURN_ADDRS = {
    "0x0000000000000000000000000000000000000000",
    "0x000000000000000000000000000000000000dead",
    "0x0000000000000000000000000000000000000001",
}


def _cache_file(data_dir: Path, chain: str, token: str) -> Path:
    # Solana addresses differ by upper and lower case; older files here were written by Claude Code
    safe = "".join(c for c in f"{chain}_{token}" if c.isalnum() or c in "_-")[:80]
    return Path(data_dir) / "narratives" / f"facts_{safe}.json"


def cached(data_dir: Path, chain: str, token: str, max_age_hours: float = 6.0) -> dict | None:
    if not token:
        return None
    try:
        d = json.loads(_cache_file(data_dir, chain, token).read_text())
        if d.get("v") != SCHEMA_VERSION:
            return None
        return {**d, "cached": True} if time.time() - float(d["t"]) <= max_age_hours * 3600 else None
    except (OSError, ValueError, KeyError, TypeError):
        return None


def _num(v) -> float:
    try:
        return float(v or 0)
    except (TypeError, ValueError):
        return 0.0


def _opt_float(v) -> float | None:
    if v is None or v == "":
        return None
    try:
        return float(v)
    except (TypeError, ValueError):
        return None


def _liq(p: dict) -> float:
    return _num((p.get("liquidity") or {}).get("usd"))


def _base(p: dict) -> dict:
    return p.get("baseToken") or {}


def _usd(v: float) -> str:
    for size, unit in ((1e9, "B"), (1e6, "M"), (1e3, "K")):
        if v >= size:
            return f"${v / size:.1f}{unit}"
    return f"${v:.0f}"


def _age(seconds: float) -> str:
    s = max(0.0, seconds)
    if s < 3600:
        return f"{max(1, int(s // 60))} menit"
    return f"{s / 3600:.0f} jam" if s < 172800 else f"{s / 86400:.0f} hari"


def _safe_url(url: str | None) -> str | None:
    u = str(url or "").strip()
    return u if u.startswith(("https://", "http://")) else None


def _iso_ts(val: str | None) -> float | None:
    if not val:
        return None
    try:
        s = str(val).replace("Z", "+00:00")
        return datetime.fromisoformat(s).astimezone(timezone.utc).timestamp()
    except ValueError:
        return None


def _clean_desc(text: str | None, limit: int = 240) -> str:
    s = re.sub(r"\s+", " ", str(text or "")).strip()
    if len(s) <= limit:
        return s
    return s[: limit - 1].rstrip(" ,;:-") + "…"


def _news(name: str, symbol: str) -> list[dict]:
    """Newest headlines that name the token; Google also returns loosely related ones."""
    words = [w for w in {name, symbol} if w and len(w) >= 2]
    if not words:
        return []
    named = re.compile("|".join(rf"(?<!\w){re.escape(w)}(?!\w)" for w in words), re.I)
    url = "https://news.google.com/rss/search?" + urllib.parse.urlencode(
        {"q": f'"{name}" (crypto OR token OR coin) when:{NEWS_DAYS}d', "hl": "en-US", "gl": "US", "ceid": "US:en"})
    req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"})
    with urllib.request.urlopen(req, timeout=10, context=ssl_context()) as r:
        root = ElementTree.fromstring(r.read(2_000_000))
    out = []
    for it in root.iter("item"):
        try:
            at = parsedate_to_datetime(it.findtext("pubDate") or "").timestamp()
        except (TypeError, ValueError):
            continue
        link = it.findtext("link") or ""
        if named.search(it.findtext("title") or "") and time.time() - at <= NEWS_DAYS * 86400 and link.startswith("https://"):
            out.append({"title": (it.findtext("title") or "").strip(), "url": link, "at": at})
    return sorted(out, key=lambda n: -n["at"])[:3]


def _links(chain: str, token: str, symbol: str) -> list[dict]:
    q = urllib.parse.quote
    meta = CHAINS.get(chain) or {}
    out: list[dict] = []
    if chain == "solana":
        out.append({"title": "RugCheck", "url": f"https://rugcheck.xyz/tokens/{q(token)}", "group": "audit"})
    elif chain in GOPLUS_CHAINS:
        out.append({"title": "GoPlus", "url": f"https://gopluslabs.io/token-security/{GOPLUS_CHAINS[chain]}/{q(token)}", "group": "audit"})
    exp_addr = meta.get("explorerAddr")
    if exp_addr:
        if chain == "solana":
            out.append({"title": "Solscan", "url": f"https://solscan.io/token/{q(token)}#holders", "group": "audit"})
        else:
            base_exp = exp_addr.replace("/address/", "/token/")
            out.append({"title": "Explorer", "url": f"{base_exp}{q(token)}", "group": "audit"})
    gt_net = GT_NETWORKS.get(chain)
    if gt_net:
        out.append({"title": "GeckoTerminal", "url": f"https://www.geckoterminal.com/{gt_net}/tokens/{q(token)}", "group": "audit"})
    rug_q = f'("{token}" OR "${symbol}") (rug OR scam OR honeypot OR dev)' if symbol else f'"{token}" (rug OR scam OR honeypot)'
    out += [
        {"title": "X: cek rug/scam", "url": f"https://x.com/search?q={q(rug_q)}&f=live", "group": "social"},
        {"title": "X: kontrak", "url": f"https://x.com/search?q={q(token)}&f=live", "group": "social"},
        {"title": f"X: ${symbol}", "url": f"https://x.com/search?q={q('$' + symbol)}&f=live", "group": "social"},
        {"title": "Google News", "url": f"https://news.google.com/search?q={q(symbol + ' crypto')}", "group": "social"},
        {"title": "Google: kontrak", "url": f"https://www.google.com/search?q={q(chr(34) + token + chr(34))}", "group": "social"},
    ]
    return out


def _fetch_gecko_info(chain: str, token: str) -> dict | None:
    net = GT_NETWORKS.get(chain)
    if not net:
        return None
    addr = token if chain == "solana" else token.lower()
    raw = http_json(f"{GECKO}/networks/{net}/tokens/{urllib.parse.quote(addr)}/info", timeout=8)
    attrs = ((raw or {}).get("data") or {}).get("attributes") if isinstance(raw, dict) else None
    return attrs if isinstance(attrs, dict) else {}


def _fetch_gecko_token(chain: str, token: str) -> dict | None:
    net = GT_NETWORKS.get(chain)
    if not net:
        return None
    addr = token if chain == "solana" else token.lower()
    raw = http_json(f"{GECKO}/networks/{net}/tokens/{urllib.parse.quote(addr)}?include=top_pools", timeout=10)
    return raw if isinstance(raw, dict) else {}


def _fetch_gecko_twins(chain: str, symbol: str) -> list[dict]:
    net = GT_NETWORKS.get(chain)
    if not net or not symbol:
        return []
    raw = http_json(
        f"{GECKO}/search/pools?query={urllib.parse.quote(symbol)}&network={net}&page=1",
        timeout=8,
    )
    return list((raw or {}).get("data") or []) if isinstance(raw, dict) else []


def _fetch_rugcheck(token: str) -> dict:
    raw = http_json(f"{RUGCHECK}/tokens/{urllib.parse.quote(token)}/report", timeout=10)
    return raw if isinstance(raw, dict) else {}


def _fetch_goplus(chain: str, token: str) -> dict | None:
    cid = GOPLUS_CHAINS.get(chain)
    if not cid:
        return None
    raw = http_json(
        f"{GOPLUS}/token_security/{cid}?contract_addresses={urllib.parse.quote(token.lower())}",
        timeout=10,
    )
    if not isinstance(raw, dict):
        return {}
    res = raw.get("result")
    if not isinstance(res, dict):
        return {}
    for k, v in res.items():
        if k.lower() == token.lower() and isinstance(v, dict):
            return v
    return {}


def _add_flag(flags: list[dict], seen: set[str], sev: str, key: str, title: str, detail: str = "") -> None:
    if key in seen:
        return
    seen.add(key)
    flags.append({"sev": sev, "key": key, "title": title, "detail": detail})


def _parse_rugcheck(rep: dict, flags: list[dict], seen: set[str], metrics: dict) -> bool:
    if not rep or not any(k in rep for k in ("mint", "token", "mintAuthority", "freezeAuthority", "risks", "topHolders", "rugged")):
        return False
    tok_obj = rep.get("token") if isinstance(rep.get("token"), dict) else {}
    mint_auth = rep.get("mintAuthority") if "mintAuthority" in rep else tok_obj.get("mintAuthority")
    freeze_auth = rep.get("freezeAuthority") if "freezeAuthority" in rep else tok_obj.get("freezeAuthority")
    if rep.get("rugged") is True:
        _add_flag(flags, seen, "danger", "rugged", "Ditandai RUGGED di RugCheck", "Token pernah terdeteksi rug pull.")
    if mint_auth:
        _add_flag(flags, seen, "danger", "mint_auth", "Mint authority masih aktif", "Dev bisa cetak token baru kapan saja dan guyur harga.")
    elif "mintAuthority" in rep or "mintAuthority" in tok_obj:
        _add_flag(flags, seen, "ok", "mint_auth_ok", "Mint authority dicabut", "Supply tidak bisa ditambah dev.")
    if freeze_auth:
        _add_flag(flags, seen, "danger", "freeze_auth", "Freeze authority masih aktif", "Dev bisa bekukan wallet dan blokir jual.")
    elif "freezeAuthority" in rep or "freezeAuthority" in tok_obj:
        _add_flag(flags, seen, "ok", "freeze_auth_ok", "Freeze authority dicabut", "Wallet tidak bisa dibekukan.")

    meta = rep.get("tokenMeta") if isinstance(rep.get("tokenMeta"), dict) else {}
    mutable = meta.get("mutable") if "mutable" in meta else rep.get("mutable")
    if mutable is True:
        _add_flag(flags, seen, "warn", "mutable_meta", "Metadata masih mutable", "Nama/ikon/link token masih bisa diubah dev.")

    holders_count = _opt_float(rep.get("totalHolders"))
    if holders_count is not None and holders_count > 0:
        metrics["holders"] = int(holders_count)
        if holders_count < 50:
            _add_flag(flags, seen, "warn", "low_holders", f"Holder sangat sedikit ({int(holders_count)})", "Gampang dimanipulasi segelintir wallet.")

    known = rep.get("knownAccounts") if isinstance(rep.get("knownAccounts"), dict) else {}
    top_holders = rep.get("topHolders") if isinstance(rep.get("topHolders"), list) else []
    insiders_flag = bool(rep.get("graphInsidersDetected")) or any(
        isinstance(h, dict) and h.get("insider") is True for h in top_holders
    )
    if insiders_flag:
        _add_flag(flags, seen, "danger", "insiders", "Terdeteksi jaringan insider / bundler", "RugCheck melihat klaster wallet terkait dev/sniper.")

    human_pcts: list[float] = []
    for h in top_holders:
        if not isinstance(h, dict):
            continue
        owner = str(h.get("owner") or h.get("address") or "")
        ka = known.get(owner) or known.get(str(h.get("address") or "")) or {}
        ka_type = str(ka.get("type") or "").upper()
        ka_name = str(ka.get("name") or "").lower()
        if ka_type in ("AMM", "LOCKER", "BURN") or any(w in ka_name for w in ("amm", "pool", "raydium", "meteora", "orca", "locker", "burn")):
            continue
        pct = _opt_float(h.get("pct") if "pct" in h else h.get("percentage"))
        if pct is not None and pct >= 0:
            human_pcts.append(pct)
    if human_pcts:
        top10 = min(100.0, sum(human_pcts[:10]))
        largest = max(human_pcts)
        metrics["top10Pct"] = round(top10, 1)
        metrics["largestHolderPct"] = round(largest, 1)
        if largest >= 20:
            _add_flag(flags, seen, "danger", "whale_single", f"1 wallet pegang {largest:.1f}% supply", "Satu wallet non-LP bisa langsung banting harga.")
        elif largest >= 10:
            _add_flag(flags, seen, "warn", "whale_single", f"Wallet terbesar pegang {largest:.1f}% supply", "Konsentrasi holder tunggal cukup tinggi.")
        if top10 >= 50:
            _add_flag(flags, seen, "danger", "top10_high", f"Top 10 holder kuasai {top10:.1f}% supply", "Sangat terkonsentrasi — rawan dump barengan.")
        elif top10 >= 30:
            _add_flag(flags, seen, "warn", "top10_high", f"Top 10 holder kuasai {top10:.1f}% supply", "Konsentrasi agak tinggi, perhatikan LP tape.")
        else:
            _add_flag(flags, seen, "ok", "top10_ok", f"Top 10 holder {top10:.1f}%", "Distribusi non-LP relatif tersebar.")

    lp_locked_vals: list[float] = []
    if _opt_float(rep.get("lpLockedPct")) is not None:
        lp_locked_vals.append(_num(rep.get("lpLockedPct")))
    for m in (rep.get("markets") or []):
        if isinstance(m, dict):
            lp = m.get("lp") if isinstance(m.get("lp"), dict) else {}
            v = _opt_float(lp.get("lpLockedPct"))
            if v is not None:
                lp_locked_vals.append(v)
    if lp_locked_vals:
        best_lock = max(lp_locked_vals)
        metrics["lpLockedPct"] = round(best_lock, 1)
        if best_lock < 10:
            _add_flag(flags, seen, "warn", "lp_lock", f"LP terkunci sangat rendah ({best_lock:.0f}%)", "Likuiditas utama bisa ditarik sewaktu-waktu.")
        elif best_lock >= 80:
            _add_flag(flags, seen, "ok", "lp_lock_ok", f"LP terkunci/burn {best_lock:.0f}%", "Risiko tarik likuiditas penuh lebih rendah.")

    extra_risks = 0
    for rk in (rep.get("risks") or []):
        if not isinstance(rk, dict) or extra_risks >= 3:
            continue
        lvl = str(rk.get("level") or "").lower()
        name = str(rk.get("name") or "").strip()
        if not name or lvl not in ("danger", "critical", "warn", "warning"):
            continue
        low = name.lower()
        if any(k in low for k in ("mint", "freeze", "mutable", "insider", "top 10", "single holder", "lp locked")):
            continue
        sev = "danger" if lvl in ("danger", "critical") else "warn"
        _add_flag(flags, seen, sev, f"rc_{low[:24]}", f"RugCheck: {name}", str(rk.get("description") or "")[:120])
        extra_risks += 1
    return True


def _parse_goplus(gp: dict, flags: list[dict], seen: set[str], metrics: dict) -> bool:
    if not gp:
        return False
    is_hp = str(gp.get("is_honeypot") or "")
    if is_hp == "1":
        _add_flag(flags, seen, "danger", "honeypot", "HONEYPOT terdeteksi (GoPlus)", "Token tidak bisa dijual setelah dibeli.")
    elif is_hp == "0" and str(gp.get("cannot_sell_all") or "") != "1":
        _add_flag(flags, seen, "ok", "not_honeypot", "Bukan honeypot (GoPlus)", "Simulasi jual dasar lolos di GoPlus.")

    if str(gp.get("honeypot_with_same_creator") or "") == "1":
        _add_flag(flags, seen, "danger", "hp_creator", "Creator pernah bikin honeypot", "Alamat deployer tercatat pernah membuat token scam.")
    if str(gp.get("cannot_sell_all") or "") == "1":
        _add_flag(flags, seen, "danger", "cannot_sell_all", "Tidak bisa jual 100% saldo", "Kontrak membatasi penjualan penuh.")
    if str(gp.get("cannot_buy") or "") == "1":
        _add_flag(flags, seen, "danger", "cannot_buy", "Pembelian diblokir kontrak", "Kontrak menolak transaksi beli normal.")
    if str(gp.get("selfdestruct") or "") == "1":
        _add_flag(flags, seen, "danger", "selfdestruct", "Kontrak punya fungsi selfdestruct", "Dev bisa menghancurkan kontrak token.")
    if str(gp.get("owner_change_balance") or "") == "1":
        _add_flag(flags, seen, "danger", "owner_balance", "Owner bisa ubah saldo holder", "Kontrak bisa menghapus/memodifikasi saldo wallet.")
    if str(gp.get("hidden_owner") or "") == "1" or str(gp.get("can_take_back_ownership") or "") == "1":
        _add_flag(flags, seen, "danger", "hidden_owner", "Owner tersembunyi / bisa ambil alih kontrak", "Kepemilikan kontrak tidak benar-benar dilepas.")

    is_open = str(gp.get("is_open_source") or "")
    if is_open == "0":
        _add_flag(flags, seen, "danger", "closed_source", "Kontrak belum verified (closed-source)", "Kode smart contract tidak terbuka untuk diaudit.")
    elif is_open == "1":
        _add_flag(flags, seen, "ok", "open_source", "Kontrak verified (open-source)", "Kode sumber terverifikasi di explorer.")

    buy_tax = _opt_float(gp.get("buy_tax"))
    sell_tax = _opt_float(gp.get("sell_tax"))
    if buy_tax is not None:
        metrics["buyTaxPct"] = round(buy_tax * 100, 1)
    if sell_tax is not None:
        metrics["sellTaxPct"] = round(sell_tax * 100, 1)
    if sell_tax is not None and sell_tax >= 0.15:
        _add_flag(flags, seen, "danger", "sell_tax", f"Pajak jual sangat tinggi ({sell_tax * 100:.1f}%)", "Bisa jadi jebakan/soft-honeypot saat keluar posisi.")
    elif sell_tax is not None and sell_tax >= 0.05:
        _add_flag(flags, seen, "warn", "sell_tax", f"Pajak jual {sell_tax * 100:.1f}%", "Memakan profit saat close/swap.")
    if buy_tax is not None and buy_tax >= 0.15:
        _add_flag(flags, seen, "danger", "buy_tax", f"Pajak beli sangat tinggi ({buy_tax * 100:.1f}%)", "Biaya masuk ekstrem.")
    elif buy_tax is not None and buy_tax >= 0.05:
        _add_flag(flags, seen, "warn", "buy_tax", f"Pajak beli {buy_tax * 100:.1f}%", "Ada pajak transfer beli.")
    if buy_tax == 0.0 and sell_tax == 0.0:
        _add_flag(flags, seen, "ok", "zero_tax", "Tax beli/jual 0%", "Tidak ada pajak transfer terdeteksi.")

    if str(gp.get("is_mintable") or "") == "1":
        _add_flag(flags, seen, "warn", "mintable", "Supply bisa di-mint lagi", "Kontrak punya fungsi cetak token baru.")
    elif str(gp.get("is_mintable") or "") == "0":
        _add_flag(flags, seen, "ok", "not_mintable", "Tidak mintable", "Tidak ada fungsi cetak supply baru.")
    if str(gp.get("is_proxy") or "") == "1":
        _add_flag(flags, seen, "warn", "proxy", "Kontrak proxy (upgradeable)", "Dev bisa mengganti logika kontrak di masa depan.")
    if str(gp.get("slippage_modifiable") or "") == "1":
        _add_flag(flags, seen, "warn", "tax_mod", "Pajak/slippage bisa diubah dev", "Dev bisa menaikkan sell tax jadi 99% kapan saja.")
    if str(gp.get("transfer_pausable") or "") == "1":
        _add_flag(flags, seen, "warn", "pausable", "Transfer bisa di-pause dev", "Trading bisa dibekukan sepihak.")
    if str(gp.get("is_blacklisted") or "") == "1":
        _add_flag(flags, seen, "warn", "blacklist", "Ada fungsi blacklist wallet", "Dev bisa memblokir alamat tertentu agar tak bisa jual.")

    dev_pct = max(_num(gp.get("creator_percent")), _num(gp.get("owner_percent"))) * 100
    if dev_pct > 0:
        metrics["devHoldingPct"] = round(dev_pct, 1)
    if dev_pct >= 20:
        _add_flag(flags, seen, "danger", "dev_hold", f"Creator/owner pegang {dev_pct:.1f}% supply", "Risiko dump langsung dari wallet dev sangat tinggi.")
    elif dev_pct >= 10:
        _add_flag(flags, seen, "warn", "dev_hold", f"Creator/owner pegang {dev_pct:.1f}% supply", "Kepemilikan dev cukup besar.")

    h_cnt = _opt_float(gp.get("holder_count"))
    if h_cnt is not None and h_cnt > 0:
        metrics["holders"] = int(h_cnt)
        if h_cnt < 50:
            _add_flag(flags, seen, "warn", "low_holders", f"Holder sangat sedikit ({int(h_cnt)})", "Gampang dimanipulasi segelintir wallet.")

    eoa_pcts: list[float] = []
    for h in (gp.get("holders") or []):
        if not isinstance(h, dict):
            continue
        addr = str(h.get("address") or "").lower()
        if addr in BURN_ADDRS or str(h.get("is_contract") or "") == "1" or str(h.get("is_locked") or "") == "1":
            continue
        p = _opt_float(h.get("percent"))
        if p is not None and p >= 0:
            eoa_pcts.append(p * 100)
    if eoa_pcts:
        top10 = min(100.0, sum(eoa_pcts[:10]))
        largest = max(eoa_pcts)
        metrics["top10Pct"] = round(top10, 1)
        metrics["largestHolderPct"] = round(largest, 1)
        if largest >= 20:
            _add_flag(flags, seen, "danger", "whale_single", f"1 wallet pegang {largest:.1f}% supply", "Satu wallet non-kontrak bisa banting harga.")
        elif largest >= 10:
            _add_flag(flags, seen, "warn", "whale_single", f"Wallet terbesar pegang {largest:.1f}% supply", "Konsentrasi holder tunggal cukup tinggi.")
        if top10 >= 50:
            _add_flag(flags, seen, "danger", "top10_high", f"Top 10 holder kuasai {top10:.1f}% supply", "Sangat terkonsentrasi — rawan dump barengan.")
        elif top10 >= 30:
            _add_flag(flags, seen, "warn", "top10_high", f"Top 10 holder kuasai {top10:.1f}% supply", "Konsentrasi agak tinggi.")
        else:
            _add_flag(flags, seen, "ok", "top10_ok", f"Top 10 holder {top10:.1f}%", "Distribusi wallet non-kontrak cukup tersebar.")

    lp_holders = gp.get("lp_holders") or []
    if isinstance(lp_holders, list) and lp_holders:
        locked = 0.0
        for lh in lp_holders:
            if not isinstance(lh, dict):
                continue
            addr = str(lh.get("address") or "").lower()
            if addr in BURN_ADDRS or str(lh.get("is_locked") or "") == "1":
                locked += _num(lh.get("percent")) * 100
        locked = min(100.0, locked)
        metrics["lpLockedPct"] = round(locked, 1)
        if locked < 10:
            _add_flag(flags, seen, "warn", "lp_lock", f"LP terkunci rendah ({locked:.0f}%)", "Cek apakah likuiditas utama ada di v3/v4 atau belum dikunci.")
        elif locked >= 80:
            _add_flag(flags, seen, "ok", "lp_lock_ok", f"LP terkunci/burn {locked:.0f}%", "Risiko tarik likuiditas penuh lebih rendah.")
    return True


def _parse_gecko_info(gt: dict, flags: list[dict], seen: set[str], metrics: dict, site: dict[str, str]) -> bool:
    if not gt:
        return False
    desc = _clean_desc(gt.get("description"))
    if desc:
        metrics["description"] = desc
    cats = [str(c).strip() for c in (gt.get("categories") or []) if str(c).strip()][:4]
    if cats:
        metrics["categories"] = cats

    gt_score = _opt_float(gt.get("gt_score"))
    if gt_score is not None:
        metrics["gtScore"] = round(gt_score, 1)
        if gt_score < 40:
            _add_flag(flags, seen, "warn", "gt_score", f"GT Score rendah ({gt_score:.0f}/100)", "Skor kualitas pool/holder/transaksi GeckoTerminal lemah.")
        elif gt_score >= 70:
            _add_flag(flags, seen, "ok", "gt_score_ok", f"GT Score {gt_score:.0f}/100", "Skor dasar GeckoTerminal cukup sehat.")

    holders = gt.get("holders") if isinstance(gt.get("holders"), dict) else {}
    h_cnt = _opt_float(holders.get("count"))
    if h_cnt is not None and h_cnt > 0 and "holders" not in metrics:
        metrics["holders"] = int(h_cnt)
        if h_cnt < 50:
            _add_flag(flags, seen, "warn", "low_holders", f"Holder sangat sedikit ({int(h_cnt)})", "Gampang dimanipulasi segelintir wallet.")
    dist = holders.get("distribution_percentage") if isinstance(holders.get("distribution_percentage"), dict) else {}
    top10 = _opt_float(dist.get("top_10"))
    if top10 is not None and "top10Pct" not in metrics:
        metrics["top10Pct"] = round(top10, 1)
        if top10 >= 50:
            _add_flag(flags, seen, "danger", "top10_high", f"Top 10 holder kuasai {top10:.1f}% supply", "Sangat terkonsentrasi — rawan dump barengan.")
        elif top10 >= 30:
            _add_flag(flags, seen, "warn", "top10_high", f"Top 10 holder kuasai {top10:.1f}% supply", "Konsentrasi agak tinggi.")

    dev_pct = _opt_float(gt.get("developer_holding_percentage"))
    if dev_pct is not None and dev_pct > 0 and "devHoldingPct" not in metrics:
        metrics["devHoldingPct"] = round(dev_pct, 1)
        if dev_pct >= 20:
            _add_flag(flags, seen, "danger", "dev_hold", f"Developer pegang {dev_pct:.1f}% supply", "Risiko dump dari wallet dev sangat tinggi.")
        elif dev_pct >= 10:
            _add_flag(flags, seen, "warn", "dev_hold", f"Developer pegang {dev_pct:.1f}% supply", "Kepemilikan dev cukup besar.")

    has_sec = False
    if str(gt.get("is_honeypot") or "").lower() in ("yes", "true", "1"):
        _add_flag(flags, seen, "danger", "honeypot", "HONEYPOT terdeteksi (GeckoTerminal)", "Token terindikasi tidak bisa dijual.")
        has_sec = True
    elif str(gt.get("is_honeypot") or "").lower() in ("no", "false", "0"):
        has_sec = True
    if str(gt.get("mint_authority") or "").lower() in ("yes", "true", "1"):
        _add_flag(flags, seen, "danger", "mint_auth", "Mint authority aktif (GeckoTerminal)", "Supply token masih bisa ditambah.")
        has_sec = True
    elif str(gt.get("mint_authority") or "").lower() in ("no", "false", "0"):
        _add_flag(flags, seen, "ok", "mint_auth_ok", "Mint authority dicabut", "Supply tidak bisa ditambah dev.")
        has_sec = True
    if str(gt.get("freeze_authority") or "").lower() in ("yes", "true", "1"):
        _add_flag(flags, seen, "danger", "freeze_auth", "Freeze authority aktif (GeckoTerminal)", "Wallet bisa dibekukan.")
        has_sec = True
    elif str(gt.get("freeze_authority") or "").lower() in ("no", "false", "0"):
        _add_flag(flags, seen, "ok", "freeze_auth_ok", "Freeze authority dicabut", "Wallet tidak bisa dibekukan.")
        has_sec = True

    for w in (gt.get("websites") or []):
        u = _safe_url(w)
        if u:
            site.setdefault(u, "Website")
    tw = str(gt.get("twitter_handle") or "").strip().lstrip("@")
    if tw and re.fullmatch(r"[A-Za-z0-9_]{1,50}", tw):
        site.setdefault(f"https://x.com/{tw}", "twitter")
    tg = str(gt.get("telegram_handle") or "").strip().lstrip("@")
    if tg and re.fullmatch(r"[A-Za-z0-9_]{1,64}", tg):
        site.setdefault(f"https://t.me/{tg}", "telegram")
    dc = _safe_url(gt.get("discord_url"))
    if dc:
        site.setdefault(dc, "discord")
    return has_sec


def _market_from_dex(own: list[dict], symbol: str, now: float) -> dict:
    top = max(own, key=_liq)
    base = _base(top)
    first = min((_num(p["pairCreatedAt"]) / 1000 for p in own if p.get("pairCreatedAt")), default=None)
    mcap = _num(top.get("marketCap"))
    fdv = _num(top.get("fdv"))
    if not mcap and fdv:
        mcap = fdv
    liq = sum(map(_liq, own))
    vol24 = sum(_num((p.get("volume") or {}).get("h24")) for p in own)
    chg = top.get("priceChange") or {}
    buys_24, sells_24, buys_1h, sells_1h = 0, 0, 0, 0
    for p in own:
        tx = p.get("txns") or {}
        t24 = tx.get("h24") or tx.get("24h") or {}
        t1 = tx.get("h1") or tx.get("1h") or {}
        buys_24 += int(_num(t24.get("buys")))
        sells_24 += int(_num(t24.get("sells")))
        buys_1h += int(_num(t1.get("buys")))
        sells_1h += int(_num(t1.get("sells")))
    boosts = max((_num((p.get("boosts") or {}).get("active")) for p in own), default=0.0)
    site: dict[str, str] = {}
    for p in own:
        info = p.get("info") or {}
        for x in (info.get("websites") or []) + (info.get("socials") or []):
            if isinstance(x, dict):
                u = _safe_url(x.get("url"))
                if u:
                    site.setdefault(u, str(x.get("type") or x.get("label") or "Website"))
    return {
        "source": "DexScreener",
        "name": base.get("name") or symbol,
        "symbol": base.get("symbol") or symbol,
        "ageSec": max(0.0, now - first) if first else None,
        "mcap": mcap,
        "fdv": fdv,
        "liq": liq,
        "topLiq": _liq(top),
        "pairs": len(own),
        "vol24": vol24,
        "chg24": _opt_float(chg.get("h24")),
        "chg1h": _opt_float(chg.get("h1")),
        "buys24": buys_24,
        "sells24": sells_24,
        "buys1h": buys_1h,
        "sells1h": sells_1h,
        "boosts": boosts,
        "site": site,
    }


def _market_from_gecko(gt_tok: dict, symbol: str, now: float) -> dict | None:
    attrs = ((gt_tok or {}).get("data") or {}).get("attributes") if isinstance(gt_tok, dict) else None
    if not isinstance(attrs, dict) or not (attrs.get("name") or attrs.get("symbol") or attrs.get("price_usd")):
        return None
    pools = [p for p in (gt_tok.get("included") or []) if isinstance(p, dict) and p.get("type") == "pool"]
    pattrs = [p.get("attributes") or {} for p in pools]
    first = min((ts for a in pattrs if (ts := _iso_ts(a.get("pool_created_at"))) is not None), default=None)
    mcap = _num(attrs.get("market_cap_usd"))
    fdv = _num(attrs.get("fdv_usd"))
    if not mcap and fdv:
        mcap = fdv
    liq = _num(attrs.get("total_reserve_in_usd")) or sum(_num(a.get("reserve_in_usd")) for a in pattrs)
    top_liq = max((_num(a.get("reserve_in_usd")) for a in pattrs), default=liq)
    vol24 = _num((attrs.get("volume_usd") or {}).get("h24")) or sum(_num((a.get("volume_usd") or {}).get("h24")) for a in pattrs)
    top_a = max(pattrs, key=lambda a: _num(a.get("reserve_in_usd")), default={})
    chg = top_a.get("price_change_percentage") or {}
    buys_24, sells_24, buys_1h, sells_1h = 0, 0, 0, 0
    for a in pattrs:
        tx = a.get("transactions") or {}
        t24 = tx.get("h24") or {}
        t1 = tx.get("h1") or {}
        buys_24 += int(_num(t24.get("buys")))
        sells_24 += int(_num(t24.get("sells")))
        buys_1h += int(_num(t1.get("buys")))
        sells_1h += int(_num(t1.get("sells")))
    return {
        "source": "GeckoTerminal",
        "name": attrs.get("name") or symbol,
        "symbol": attrs.get("symbol") or symbol,
        "ageSec": max(0.0, now - first) if first else None,
        "mcap": mcap,
        "fdv": fdv,
        "liq": liq,
        "topLiq": top_liq,
        "pairs": len(pattrs) or 1,
        "vol24": vol24,
        "chg24": _opt_float(chg.get("h24")),
        "chg1h": _opt_float(chg.get("h1")),
        "buys24": buys_24,
        "sells24": sells_24,
        "buys1h": buys_1h,
        "sells1h": sells_1h,
        "boosts": 0.0,
        "site": {},
    }


def _evaluate_market_flags(mkt: dict, site: dict[str, str], flags: list[dict], seen: set[str]) -> None:
    b24, s24 = mkt["buys24"], mkt["sells24"]
    b1, s1 = mkt["buys1h"], mkt["sells1h"]
    if b24 >= 15 and s24 == 0:
        _add_flag(flags, seen, "danger", "zero_sells", f"24j ada {b24} beli tapi 0 jual", "Indikasi kuat honeypot / jual diblokir.")
    elif b24 >= 20 and s24 / max(1, b24) < 0.08:
        _add_flag(flags, seen, "warn", "low_sells", f"Jual sangat timpang ({b24} beli vs {s24} jual)", "Cek simulasi jual dulu sebelum masuk.")
    if s1 >= 15 and b1 > 0 and s1 / b1 >= 2.5 and mkt["chg1h"] is not None and mkt["chg1h"] <= -15:
        _add_flag(flags, seen, "warn", "sell_wave", f"Tekanan jual 1j deras ({s1} jual vs {b1} beli)", f"Harga 1j {mkt['chg1h']:+.1f}% — bisa lagi distribusi.")

    if mkt["chg1h"] is not None and mkt["chg1h"] <= -35:
        _add_flag(flags, seen, "danger", "crash_1h", f"Harga anjlok {mkt['chg1h']:+.1f}% dalam 1 jam", "Gerak ekstrem — rawan rug / exit liquidity.")
    elif mkt["chg24"] is not None and mkt["chg24"] <= -60:
        _add_flag(flags, seen, "warn", "crash_24h", f"Harga turun {mkt['chg24']:+.1f}% dalam 24 jam", "Tren turun tajam, hati-hati jadi exit liquidity.")

    if mkt["mcap"] >= 50_000 and mkt["liq"] > 0:
        liq_pct = mkt["liq"] / mkt["mcap"] * 100
        if liq_pct < 2.0:
            _add_flag(flags, seen, "warn", "thin_liq_mcap", f"Likuiditas cuma {liq_pct:.1f}% dari mcap", "Pool tipis dibanding valuasi — slippage & risiko tarik LP tinggi.")
    if 0 < mkt["liq"] < 5_000:
        _add_flag(flags, seen, "warn", "low_liq", f"Total likuiditas tipis ({_usd(mkt['liq'])})", "Gampang digoyang order kecil.")

    if mkt["mcap"] > 0 and mkt["fdv"] >= 2.5 * mkt["mcap"]:
        ratio = mkt["fdv"] / mkt["mcap"]
        _add_flag(flags, seen, "warn", "fdv_gap", f"FDV {_usd(mkt['fdv'])} jauh di atas mcap ({ratio:.1f}x)", "Ada suplai terkunci/belum beredar besar — risiko dilusi.")

    if mkt["ageSec"] is not None and mkt["ageSec"] < 6 * 3600:
        _add_flag(flags, seen, "warn", "very_new", f"Umur pair baru {_age(mkt['ageSec'])}", "Token baru rilis adalah fase risiko rug paling tinggi.")

    if mkt["boosts"] > 0 and not site:
        _add_flag(flags, seen, "warn", "boost_no_site", f"Pasang boost berbayar ({mkt['boosts']:.0f}) tanpa link resmi", "Pola promosi berbayar tanpa identitas jelas.")
    elif not site:
        _add_flag(flags, seen, "warn", "no_socials", "Belum ada website/sosmed resmi terdaftar", "Susah verifikasi tim & komunitas asli.")


def _summarize_risk(flags: list[dict], audited: bool, chain: str) -> dict:
    order = {"danger": 0, "warn": 1, "info": 2, "ok": 3}
    ordered = sorted(flags, key=lambda f: order.get(f["sev"], 9))
    n_danger = sum(1 for f in ordered if f["sev"] == "danger")
    n_warn = sum(1 for f in ordered if f["sev"] == "warn")
    if n_danger:
        level = "BAHAYA"
        label = f"{n_danger} bahaya" + (f" · {n_warn} peringatan" if n_warn else "")
    elif n_warn or not audited:
        level = "WASPADA"
        if n_warn and not audited:
            label = f"{n_warn} peringatan · kontrak belum teraudit otomatis"
        elif n_warn:
            label = f"{n_warn} peringatan perlu dicek"
        else:
            cname = (CHAINS.get(chain) or {}).get("name") or chain
            label = f"Belum ada audit kontrak otomatis di {cname}"
    else:
        level = "RENDAH"
        label = "Tidak ada bendera merah otomatis (tetap cek manual)"
    return {"level": level, "label": label, "audited": audited, "flags": ordered}


def research(data_dir: Path, chain: str, token: str, symbol: str, force: bool = False) -> dict:
    meta = CHAINS.get(chain) or {}
    slug = meta.get("dexscreener")
    gt_net = GT_NETWORKS.get(chain)
    if (not slug and not gt_net) or not token:
        return {"ok": False, "error": "Token atau chain nggak dikenal"}

    if not force:
        hit = cached(data_dir, chain, token)
        if hit:
            return hit

    gecko_only = bool(meta.get("geckoOnly"))
    q = urllib.parse.quote
    same = (lambda a: a == token) if chain == "solana" else (lambda a: (a or "").lower() == token.lower())
    status: dict[str, str] = {}

    with ThreadPoolExecutor(5) as ex:
        pairs_f = ex.submit(http_json, f"{DEX}/token-pairs/v1/{slug}/{q(token)}", timeout=10) if (slug and not gecko_only) else None
        twins_f = (
            ex.submit(http_json, f"{DEX}/latest/dex/search?q={q(symbol)}", timeout=10)
            if (slug and not gecko_only and symbol)
            else (ex.submit(_fetch_gecko_twins, chain, symbol) if (gecko_only and symbol) else None)
        )
        gt_info_f = ex.submit(_fetch_gecko_info, chain, token) if gt_net else None
        gt_tok_f = ex.submit(_fetch_gecko_token, chain, token) if gecko_only else None
        sec_f = (
            ex.submit(_fetch_rugcheck, token)
            if chain == "solana"
            else (ex.submit(_fetch_goplus, chain, token) if chain in GOPLUS_CHAINS else None)
        )

        pairs, pairs_err = None, None
        if pairs_f:
            try:
                pairs = pairs_f.result()
                status["dexscreener"] = "ok"
            except Exception as exc:  # noqa: BLE001 - shown in the box, with the search links
                pairs_err = str(exc)[:120]
                status["dexscreener"] = "failed"

        twins = None
        if twins_f:
            try:
                raw_t = twins_f.result()
                twins = raw_t if gecko_only else ((raw_t or {}).get("pairs") or [])
            except Exception:  # noqa: BLE001 - said in the text below
                twins = None

        gt_info, gt_info_ok = {}, False
        if gt_info_f:
            try:
                gt_info = gt_info_f.result() or {}
                gt_info_ok = True
                status["geckoterminal"] = "ok" if gt_info else "empty"
            except Exception:  # noqa: BLE001 - fallback cleanly
                gt_info = {}
                status["geckoterminal"] = "failed"

        gt_tok, gt_tok_err = None, None
        if gt_tok_f:
            try:
                gt_tok = gt_tok_f.result() or {}
                status["geckoterminal"] = "ok" if ((gt_tok.get("data") or {}).get("attributes")) else status.get("geckoterminal", "empty")
            except Exception as exc:  # noqa: BLE001
                gt_tok_err = str(exc)[:120]
                status["geckoterminal"] = "failed"

        sec_raw, sec_failed = None, False
        if sec_f:
            try:
                sec_raw = sec_f.result() or {}
                status["security"] = "ok" if sec_raw else "empty"
            except Exception:  # noqa: BLE001
                sec_failed = True
                status["security"] = "failed"
        else:
            status["security"] = "unsupported"

    base_links = _links(chain, token, symbol)
    if gecko_only and gt_tok is None:
        return {"ok": False, "error": f"GeckoTerminal gagal dibaca ({gt_tok_err}). Coba lagi, atau cari manual:", "sources": base_links}
    if not gecko_only and pairs is None:
        return {"ok": False, "error": f"DexScreener gagal dibaca ({pairs_err}). Coba lagi, atau cari manual:", "sources": base_links}

    own = [p for p in (pairs if isinstance(pairs, list) else []) if isinstance(p, dict) and same(_base(p).get("address"))]
    now = time.time()
    whole = (twins is not None or not symbol) and not sec_failed

    mkt = _market_from_dex(own, symbol, now) if own else (_market_from_gecko(gt_tok, symbol, now) if gt_tok else None)
    flags: list[dict] = []
    seen: set[str] = set()
    metrics: dict = {}
    site: dict[str, str] = dict(mkt["site"]) if mkt else {}

    audited = False
    if chain == "solana" and isinstance(sec_raw, dict) and sec_raw:
        audited = _parse_rugcheck(sec_raw, flags, seen, metrics) or audited
    elif chain in GOPLUS_CHAINS and isinstance(sec_raw, dict) and sec_raw:
        audited = _parse_goplus(sec_raw, flags, seen, metrics) or audited
    elif sec_failed:
        api_name = "RugCheck" if chain == "solana" else "GoPlus"
        _add_flag(flags, seen, "info", "sec_failed", f"Audit {api_name} gagal dibaca", "Coba refresh lagi atau cek manual di link audit.")

    if gt_info:
        audited = _parse_gecko_info(gt_info, flags, seen, metrics, site) or audited

    if not audited and not sec_failed:
        cname = meta.get("name") or chain
        _add_flag(
            flags, seen, "info", "unaudited",
            f"Kontrak belum teraudit otomatis di {cname}",
            "Cek manual di explorer & pastikan bisa dijual sebelum masuk size besar.",
        )

    lines: list[str] = []
    if mkt:
        name = mkt["name"]
        sym = mkt["symbol"]
        _evaluate_market_flags(mkt, site, flags, seen)
        lines.append(
            f"**{name}** (${sym})" + (f", pair pertama {_age(mkt['ageSec'])} lalu" if mkt["ageSec"] is not None else "")
        )
        lines.append(
            f"Mcap {_usd(mkt['mcap']) if mkt['mcap'] else '?'} · likuiditas {_usd(mkt['liq'])} di {mkt['pairs']} pair · "
            f"volume 24 jam {_usd(mkt['vol24'])}"
        )
        if mkt["chg24"] is not None:
            lines.append(
                f"Harga 24 jam {mkt['chg24']:+.1f}%"
                + (f", 1 jam {mkt['chg1h']:+.1f}%" if mkt["chg1h"] is not None else "")
            )
        if mkt["buys24"] or mkt["sells24"]:
            lines.append(f"Transaksi 24 jam: {mkt['buys24']} beli · {mkt['sells24']} jual")
        if mkt["boosts"]:
            lines.append(f"Lagi pasang boost berbayar di DexScreener ({mkt['boosts']:.0f})")
        if metrics.get("description"):
            lines.append(f"**Tentang:** {metrics['description']}")
        if metrics.get("categories"):
            lines.append("**Kategori:** " + ", ".join(metrics["categories"]))
        lines.append("**Link resmi:** " + (", ".join(dict.fromkeys(site.values())) if site else "nggak ada yang terdaftar"))
        official_links = [{"title": t, "url": u, "group": "official"} for u, t in site.items()][:4]
    else:
        name = (gt_info.get("name") if isinstance(gt_info, dict) else None) or symbol
        sym = (gt_info.get("symbol") if isinstance(gt_info, dict) else None) or symbol
        lines.append("Token ini belum ada di GeckoTerminal." if gecko_only else "Token ini belum ada di DexScreener.")
        official_links = [{"title": t, "url": u, "group": "official"} for u, t in site.items()][:4]

    # Copycat / same-ticker check
    own_top_liq = mkt["topLiq"] if mkt else 0.0
    if twins is None and symbol:
        lines.append("**Ticker kembar:** gagal dicek")
    elif symbol:
        other: dict[str, float] = {}
        if gecko_only:
            for p in (twins or []):
                if not isinstance(p, dict):
                    continue
                rel = ((p.get("relationships") or {}).get("base_token") or {}).get("data") or {}
                tid = str(rel.get("id") or "")
                addr = tid.split("_", 1)[1] if "_" in tid else tid
                a = p.get("attributes") or {}
                pname = str(a.get("name") or "")
                base_sym = pname.split("/")[0].strip().lower()
                if addr and base_sym == symbol.lower() and not same(addr):
                    other[addr.lower()] = max(other.get(addr.lower(), 0.0), _num(a.get("reserve_in_usd")))
        else:
            for p in (twins or []):
                if not isinstance(p, dict):
                    continue
                b = _base(p)
                if p.get("chainId") == slug and (b.get("symbol") or "").lower() == symbol.lower() and not same(b.get("address")):
                    other[str(b.get("address"))] = max(other.get(str(b.get("address")), 0.0), _liq(p))
        big = max(other.values(), default=0.0)
        if other and big > own_top_liq:
            _add_flag(
                flags, seen, "danger", "bigger_twin",
                f"Ada token kembar lebih besar ({_usd(big)})",
                f"{len(other)} token lain dengan ticker sama di chain ini — cek ulang alamat kontrak, rawan tiruan.",
            )
        elif other:
            _add_flag(
                flags, seen, "info", "twin_smaller",
                f"Ada {len(other)} ticker kembar lebih kecil ({_usd(big)})",
                "Pastikan alamat kontrak sudah sesuai target.",
            )
        lines.append("**Ticker kembar di chain ini:** " + (
            f"{len(other)} token lain, yang terbesar likuiditasnya {_usd(big)}"
            + (". Lebih besar dari token ini, cek lagi alamat kontraknya" if big > own_top_liq else "")
            if other else "nggak ketemu di hasil pencarian"
        ))

    # Holder / Security summary line in text
    sec_bits: list[str] = []
    if metrics.get("holders") is not None:
        sec_bits.append(f"{metrics['holders']:,} holder")
    if metrics.get("top10Pct") is not None:
        sec_bits.append(f"top 10: {metrics['top10Pct']:.1f}%")
    if metrics.get("devHoldingPct") is not None:
        sec_bits.append(f"dev: {metrics['devHoldingPct']:.1f}%")
    if metrics.get("lpLockedPct") is not None:
        sec_bits.append(f"LP lock: {metrics['lpLockedPct']:.0f}%")
    if metrics.get("gtScore") is not None:
        sec_bits.append(f"GT Score: {metrics['gtScore']:.0f}/100")
    if sec_bits:
        lines.append("**Keamanan & holder:** " + " · ".join(sec_bits))

    news_links: list[dict] = []
    try:
        news = _news(name, symbol) if name else []
        status["news"] = "ok"
        lines.append(f"**Berita {NEWS_DAYS} hari:** " + ("" if news else "nggak ketemu"))
        lines += [f"• {n['title']} ({_age(now - n['at'])} lalu)" for n in news]
        news_links = [{"title": f"Berita {i}", "url": n["url"], "group": "news"} for i, n in enumerate(news, 1)]
    except Exception:  # noqa: BLE001 - the rest still stands
        status["news"] = "failed"
        lines.append("**Berita:** gagal dicek")
        whole = False

    risk = _summarize_risk(flags, audited, chain)
    risk_head = [f"**Risiko rug:** {risk['level']} — {risk['label']}"]
    for fl in risk["flags"]:
        if fl["sev"] == "danger":
            risk_head.append(f"⛔ {fl['title']}" + (f" — {fl['detail']}" if fl["detail"] else ""))
        elif fl["sev"] == "warn":
            risk_head.append(f"⚠ {fl['title']}" + (f" — {fl['detail']}" if fl["detail"] else ""))

    all_links = official_links + base_links + news_links
    story = {
        "name": name,
        "symbol": sym if mkt else symbol,
        "description": metrics.get("description") or "",
        "categories": metrics.get("categories") or [],
        "age": _age(mkt["ageSec"]) if (mkt and mkt["ageSec"] is not None) else None,
        "mcapUsd": mkt["mcap"] if mkt else None,
        "fdvUsd": mkt["fdv"] if mkt else None,
        "liqUsd": mkt["liq"] if mkt else None,
        "vol24hUsd": mkt["vol24"] if mkt else None,
        "pairs": mkt["pairs"] if mkt else 0,
        "chg1h": mkt["chg1h"] if mkt else None,
        "chg24h": mkt["chg24"] if mkt else None,
        "buys24h": mkt["buys24"] if mkt else None,
        "sells24h": mkt["sells24"] if mkt else None,
        "holders": metrics.get("holders"),
        "top10Pct": metrics.get("top10Pct"),
        "devHoldingPct": metrics.get("devHoldingPct"),
        "lpLockedPct": metrics.get("lpLockedPct"),
        "gtScore": metrics.get("gtScore"),
        "buyTaxPct": metrics.get("buyTaxPct"),
        "sellTaxPct": metrics.get("sellTaxPct"),
        "boosts": mkt["boosts"] if mkt else 0,
    }

    res = {
        "ok": True,
        "v": SCHEMA_VERSION,
        "t": now,
        "chain": chain,
        "token": token,
        "symbol": symbol,
        "risk": risk,
        "story": story,
        "sourcesStatus": status,
        "text": "\n".join(risk_head + lines),
        "sources": all_links,
    }
    if not whole or (gt_net and not gt_info_ok and gecko_only):  # a core source was down: ask again next time
        return res
    p = _cache_file(data_dir, chain, token)
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(json.dumps(res))
    return res

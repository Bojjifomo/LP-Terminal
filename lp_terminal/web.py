"""Unified Multi-Chain Web Server for LP Terminal (Elysium · Robinhood Chain · Solana DLMM).

Serves the full unabridged LP Terminal UI with 100% real on-chain engines:
- Elysium (99901): adapters/elysium swap index, pool book, NFT portfolio, depth, LP tape, Tight, KyberSwap -> USDC
- Robinhood Chain (4663): adapters/rh swap index, pool book, NFT portfolio, sparklines, range bars, Tight, USDG
- Solana DLMM: Meteora DLMM pools, Solana RPC balances, Jupiter -> USDC
Plus shared upgrades: Multi-chain ALL Overview, 1-Click Auto Presets, Trailing/Breakeven Stop, Risk Radar.
"""
from __future__ import annotations

import concurrent.futures
import gzip
import hmac
import ipaddress
import json
import os
import subprocess
import sys
import threading
import time
import traceback
import urllib.parse
import uuid
from datetime import datetime
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

from . import __version__, engines
from dlmm_pro import api as dlmm_pro
from ink_terminal import alerts as ink_alerts, engine as ink, preflight as ink_preflight
from xlayer_terminal import alerts as xlayer_alerts, engine as xlayer, preflight as xlayer_preflight
from .core import cashbook, closed_history, execution, cockpit, limits, pending_open, preflight, problems, rpc_switch, solana_recovery
from .core import pnl_calendar, pool_alerts, wallet_copy, wire_signal
from .adapters.evm.adapter import EvmAdapter
from .adapters.solana.adapter import SolanaAdapter
from .cli import DATA, REPO_ROOT, load_chain_config, load_env, practice_mode
from .core import auto, backlog, chains, edge_lab, feed, filters, journal, last_closes, lptape, narrative, notify, paper_arena, payoff, range_bench, range_guard, settings, ta_range, tight

STATIC = Path(__file__).resolve().parent / "web"
TP_CHOICES = (3, 5, 10, 20)
_TAILSCALE = (ipaddress.ip_network("100.64.0.0/10"), ipaddress.ip_network("fd7a:115c:a1e0::/48"))

AUTO_PRESETS: dict[str, dict] = {
    "safe": {"label": "🛡 Safe (TP +10% · Trail +5%/−2% · BE +4% · Re · Claim $12)", "tp": 10, "trailStart": 5, "trailDrop": 2, "beAt": 4, "above": "reentry", "below": "hold", "flip": "off", "claimMode": "claim_swap", "claimMinUsd": 12, "claimMaxTokenUsd": 8, "claimEveryHours": 6, "claimOnAbove": True},
    "runner": {"label": "📈 Runner (Trail +8%/−3% · BE +5% · Re · Claim $12)", "tp": "", "trailStart": 8, "trailDrop": 3, "beAt": 5, "above": "reentry", "below": "hold", "flip": "off", "claimMode": "claim_swap", "claimMinUsd": 12, "claimMaxTokenUsd": 8, "claimEveryHours": 6, "claimOnAbove": True},
    "flip_pro": {"label": "🔁 Flip Pro (Flip Auto · Trail +10%/−3% · Claim $15)", "tp": 20, "trailStart": 10, "trailDrop": 3, "beAt": "", "above": "hold", "below": "hold", "flip": "auto", "claimMode": "claim_swap", "claimMinUsd": 15, "claimMaxTokenUsd": 10, "claimEveryHours": 8, "claimOnAbove": False},
    "scalp": {"label": "⚡ Scalp (TP +5% · Trail +3%/−1.5% · SL −10%)", "tp": 5, "sl": 10, "trailStart": 3, "trailDrop": 1.5, "beAt": "", "above": "hold", "below": "hold", "flip": "off", "claimMode": "claim_swap", "claimMinUsd": 10, "claimMaxTokenUsd": 8, "claimEveryHours": "", "claimOnAbove": True},
    "clear": {"label": "✕ Matikan semua rule", "tp": "", "sl": "", "trailStart": "", "trailDrop": "", "beAt": "", "above": "hold", "below": "hold", "flip": "off", "claimMode": "off"},
}

ADAPTERS: dict[str, EvmAdapter | SolanaAdapter] = {}
STORES: dict[str, auto.Store] = {}
_prefs_lock = threading.Lock()
_watch_lock = threading.Lock()


def _git_version() -> str:
    try:
        out = subprocess.check_output(["git", "rev-parse", "--short", "HEAD"], cwd=str(REPO_ROOT), stderr=subprocess.DEVNULL, text=True).strip()
        return f"v{__version__} · {out}" if out else f"v{__version__}"
    except Exception:
        return f"v{__version__}"


VERSION = _git_version()
UPDATE_NOTE = os.environ.get("LP_UPDATE_NOTE", "").strip()[:240]      # from the launcher: why this is still the old version


INK_LIKE = {"ink": ink, "xlayer": xlayer}                 # the same engine, once per chain


def init_runtime() -> None:
    DATA.mkdir(parents=True, exist_ok=True)
    feed.init(DATA)
    backlog.bind(DATA)
    for cid in chains.ALL_CHAINS:
        if cid not in ADAPTERS:
            ADAPTERS[cid] = {"solana": SolanaAdapter, "ink": ink.InkAdapter, "xlayer": xlayer.InkAdapter}.get(cid, EvmAdapter)(cid, DATA)
        if cid not in STORES:
            STORES[cid] = auto.Store(DATA / cid)


def _jload(path: Path, default):
    try:
        return json.loads(path.read_text())
    except Exception:
        return default


def _jsave(path: Path, obj) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    # One name per write: two threads sharing a temp file took it away from each other.
    tmp = path.with_name(f"{path.name}.{uuid.uuid4().hex}.tmp")
    try:
        tmp.write_text(json.dumps(obj, indent=1, default=str))
        tmp.replace(path)
    finally:
        tmp.unlink(missing_ok=True)


def _save_pf(cid: str, wallet: str, pf: dict) -> None:
    """The disk copy only speeds up the next start. Failing to write it must not stop an auto-rule check."""
    try:
        _jsave(DATA / cid / "pf_cache.json", {"wallet": wallet.lower(), "data": pf})
    except OSError as exc:
        backlog.error("simpan cache portfolio", cid, exc)


def get_watchlist(chain_id: str) -> list[dict]:
    with _watch_lock:
        d = _jload(DATA / chain_id / "watchlist.json", [])
        return d if isinstance(d, list) else []


def toggle_watchlist(chain_id: str, pool: str, symbol: str = "") -> list[dict]:
    with _watch_lock:
        p = DATA / chain_id / "watchlist.json"
        lst = _jload(p, [])
        if not isinstance(lst, list):
            lst = []
        pid = pool.lower()
        if any((x.get("pool") if isinstance(x, dict) else x) == pid for x in lst):
            lst = [x for x in lst if (x.get("pool") if isinstance(x, dict) else x) != pid]
        else:
            lst.append({"pool": pid, "symbol": symbol, "at": time.time()})
        _jsave(p, lst)
        return lst


def is_allowed_address(addr: str) -> bool:
    try:
        ip = ipaddress.ip_address(addr)
    except ValueError:
        return False
    if ip.is_loopback:
        return True
    if any(ip in net for net in _TAILSCALE):
        return True
    allow_lan = os.environ.get("LP_WEB_ALLOW_LAN", "").strip().lower() in ("1", "true", "yes")
    return allow_lan and any(ip in ipaddress.ip_network(n) for n in (
        "10.0.0.0/8", "172.16.0.0/12", "192.168.0.0/16", "fc00::/7"))


def _resolve_chain(q: dict, headers, body: dict | None = None) -> str:
    raw = (q.get("chain") or (body or {}).get("chain") or headers.get("X-LP-Chain") or "elysium").strip().lower()
    return raw if raw in chains.CHAINS else "elysium"


_CACHE_LOCK = threading.Lock()
_POOL_CACHE: dict[str, dict] = {}
_PF_CACHE: dict[str, dict] = {}
_REFRESHING: set[str] = set()


def _fetch_pools_live(cid: str, cfg: dict, force: bool = True) -> dict:
    short = chains.CHAINS.get(cid, {}).get("short") or cid.upper()
    tkey = f"pools:{cid}"
    feed.task_start(tkey, cid, "scan", f"[{short}] Scan pools", detail="Mengambil data pool, fee & volume…")
    try:
        if cid == "elysium":
            eng = engines.ensure_elysium()
            if eng is not None:
                eng.use(cfg)
                out = eng.pool_rows(force=force)
                out.setdefault("t", time.time())
                return out
        elif cid == "rh":
            eng = engines.ensure_rh()
            if eng is not None:
                eng.use(cfg)
                out = eng.pool_rows(force=force)
                out.setdefault("t", time.time())
                return out
        elif cid == "solana":
            out = engines.solana_pools(cfg, force=force)
            if out is not None:
                return out
        elif cid == "bnb":
            out = engines.bnb_pools(cfg, force=force)
            if out is not None:
                return out
        elif cid in INK_LIKE:
            out = INK_LIKE[cid].pools(cfg, force=force)
            if out is not None:
                return out
        data = ADAPTERS[cid].pools(cfg, force=force)
        rows = data.get("rows") or []
        return {
            **data,
            "t": data.get("t") or time.time(),
            "pingCfg": cfg["ping"],
            "index": {"pools": len(rows), "coverageHours": 1.0, "swaps": sum(int((r.get("swaps") or {}).get("1h") or 0) for r in rows)},
            "ethUsd": data.get("ethUsd") or None,
        }
    finally:
        feed.task_end(tkey)


def _refresh_pools_bg(cid: str) -> None:
    key = f"pools:{cid}"
    with _CACHE_LOCK:
        if key in _REFRESHING:
            return
        _REFRESHING.add(key)

    def _run():
        try:
            cfg = load_chain_config(cid)
            fresh = _fetch_pools_live(cid, cfg, force=True)
            with _CACHE_LOCK:
                _POOL_CACHE[cid] = fresh
            _jsave(DATA / cid / "pools_cache.json", fresh)
            pool_alerts.saw(DATA, cid, fresh)
        except Exception as exc:
            backlog.error("scan pool", cid, exc)
            print(f"[pools:{cid}] bg refresh: {exc}", file=sys.stderr, flush=True)
        finally:
            with _CACHE_LOCK:
                _REFRESHING.discard(key)

    threading.Thread(target=_run, daemon=True, name=f"pools-bg-{cid}").start()


def get_pools(chain_id: str, force: bool = False) -> dict:
    init_runtime()
    cid = chains.get_chain(chain_id)["id"]
    cfg = load_chain_config(cid)
    ttl = max(30, int(float(cfg["web"].get("refreshMin", 2)) * 60))
    now = time.time()
    if not force:
        with _CACHE_LOCK:
            hit = _POOL_CACHE.get(cid)
        if hit is None:
            disk = _jload(DATA / cid / "pools_cache.json", None)
            if isinstance(disk, dict) and disk.get("rows") and isinstance(disk.get("ping"), dict):
                with _CACHE_LOCK:
                    _POOL_CACHE[cid] = disk
                hit = disk
        if hit is not None:
            if now - float(hit.get("t") or 0) >= ttl:
                _refresh_pools_bg(cid)
            return hit
    fresh = _fetch_pools_live(cid, cfg, force=True)
    with _CACHE_LOCK:
        _POOL_CACHE[cid] = fresh
    _jsave(DATA / cid / "pools_cache.json", fresh)
    pool_alerts.saw(DATA, cid, fresh)
    return fresh


def _fetch_portfolio_live(cid: str, w: str, cfg: dict, force: bool = True) -> dict:
    ad = ADAPTERS[cid]
    short = ad.meta.get("short") or cid.upper()
    tkey = f"pf:{cid}"
    w_lbl = f"{w[:6]}…{w[-4:]}" if len(w) > 12 else (w or "read-only")
    feed.task_start(tkey, cid, "portfolio", f"[{short}] Sync portfolio", detail=f"Membaca posisi & saldo ({w_lbl})…")
    try:
        pf = None
        if cid == "elysium" and w:
            eng = engines.ensure_elysium()
            if eng is not None:
                eng.use(cfg)
                pf = eng.portfolio_of(w, force=force)
        elif cid == "rh" and w:
            eng = engines.ensure_rh()
            if eng is not None:
                eng.use(cfg)
                pf = engines.normalize_rh_portfolio(eng.portfolio_of(w, force=force))
        elif cid == "solana" and w:
            pf = engines.solana_portfolio(w, cfg, balances_fn=ad.balances)
        elif cid == "bnb" and w:
            pf = engines.bnb_portfolio(w, cfg)
        elif cid in INK_LIKE and w:
            pf = INK_LIKE[cid].portfolio(w)
        if pf is None:
            pf = ad.portfolio(w, cfg, force=force)
        preflight.observe(cid, pf)
        _cash_seen(cid, w, pf)
        _grant_rules(cid, w, pf)
        if pf.get("error"):
            backlog.error("baca portfolio", cid, message=str(pf["error"]))
        for warning in pf.get("warnings") or []:
            backlog.error("baca portfolio", cid, message=str(warning))
        bal = pf.get("balances") or {}
        norm_bal = {
            "usdc": bal.get("usdc") if bal.get("usdc") is not None else bal.get("quote"),
            "hype": bal.get("hype") if bal.get("hype") is not None else bal.get("native"),
            "whype": bal.get("whype") or 0,
            "quoteSymbol": bal.get("quoteSymbol") or ad.meta["defaultQuote"],
            "nativeSymbol": bal.get("nativeSymbol") or ad.meta["nativeSymbol"],
            **bal,
        }
        return {
            **pf,
            "t": pf.get("t") or time.time(),
            "chain": cid,
            "balances": norm_bal,
            "leftovers": pf.get("leftovers") or [],
        }
    except Exception as exc:
        if getattr(exc, "rpc", True):                    # Meteora's data API being busy is no RPC fault
            preflight.observe(cid, exc)
        raise
    finally:
        feed.task_end(tkey)


def _refresh_pf_bg(cid: str, w: str) -> None:
    ckey = f"{cid}:{w.lower()}"
    rkey = f"pf:{ckey}"
    with _CACHE_LOCK:
        if rkey in _REFRESHING:
            return
        _REFRESHING.add(rkey)

    def _run():
        try:
            cfg = load_chain_config(cid)
            fresh = _fetch_portfolio_live(cid, w, cfg, force=True)
            with _CACHE_LOCK:
                _PF_CACHE[ckey] = fresh
            if w:
                _save_pf(cid, w, fresh)
        except Exception as exc:
            backlog.error("sync portfolio", cid, exc)
            print(f"[pf:{cid}] background refresh failed", file=sys.stderr, flush=True)
        finally:
            with _CACHE_LOCK:
                _REFRESHING.discard(rkey)

    threading.Thread(target=_run, daemon=True, name=f"pf-bg-{cid}").start()


def _recent_closes(cid: str) -> list[dict]:
    try:
        return last_closes.recent(DATA, cid)
    except Exception as exc:                             # a note about the past never blocks the portfolio
        backlog.error("baca penutupan terakhir", cid, exc)
        return []


def get_portfolio(chain_id: str, wallet_override: str = "", force: bool = False) -> dict:
    init_runtime()
    cid = chains.get_chain(chain_id)["id"]
    cfg = load_chain_config(cid)
    ad = ADAPTERS[cid]
    w = wallet_override.strip() or ad.wallet_from_env()
    ttl = max(30, int(float(cfg["web"].get("refreshMin", 2)) * 60))
    ckey = f"{cid}:{w.lower()}"
    pf = None
    if not force:
        with _CACHE_LOCK:
            pf = _PF_CACHE.get(ckey)
        if pf is None and w:
            disk = _jload(DATA / cid / "pf_cache.json", None)
            if isinstance(disk, dict) and disk.get("wallet") == w.lower() and isinstance(disk.get("data"), dict):
                pf = disk["data"]
                with _CACHE_LOCK:
                    _PF_CACHE[ckey] = pf
        if pf is not None:
            if time.time() - float(pf.get("t") or 0) >= ttl:
                _refresh_pf_bg(cid, w)
    if pf is None:
        pf = _fetch_portfolio_live(cid, w, cfg, force=True)
        with _CACHE_LOCK:
            _PF_CACHE[ckey] = pf
        if w:
            _save_pf(cid, w, pf)
    with _CACHE_LOCK:
        cached_pools = _POOL_CACHE.get(cid)
    engines.enrich_portfolio_apy(cid, pf, cached_pools)
    return {
        **pf,
        "auto": STORES[cid].view(),
        "closed": _recent_closes(cid),
        "autoCheckSec": max(30, int(float(cfg["web"].get("autoExitCheckMin", 1)) * 60)),
        "practice": practice_mode(),
        "phone": notify.channels(),
        "exitsCfg": cfg.get("exits") or {},
        "tpChoices": list(TP_CHOICES),
        "presets": {k: v["label"] for k, v in AUTO_PRESETS.items()},
    }


def get_overview(force: bool = False) -> dict:
    """Multi-chain ALL overview: aggregates live positions, fees, PnL, and wallet balances across all 3 chains."""
    init_runtime()
    by_chain, more = {}, {}
    tot_net = tot_fees = tot_pnl = tot_dep = tot_wallet = 0.0
    tot_pos = 0

    def _one(cid: str):
        try:
            pf = get_portfolio(cid, "", force=force)
            b = pf.get("balances") or {}
            net_val = pf.get("valueUsd") if pf.get("valueUsd") is not None else pf.get("netUsd")
            w_usd = pf.get("walletUsd")
            if w_usd is None and b:
                nat_px = float(pf.get("solUsd") or pf.get("bnbUsd") or pf.get("ethUsd") or 0)
                w_usd = float(b.get("usdc") or 0) + (float(b.get("hype") or 0) + float(b.get("whype") or 0)) * nat_px
            return cid, {
                "name": chains.CHAINS[cid]["name"], "short": chains.CHAINS[cid]["short"],
                "icon": chains.CHAINS[cid]["icon"], "wallet": ADAPTERS[cid].wallet_from_env(),
                "count": len(pf.get("rows") or []),
                "netUsd": round(float(net_val or 0), 2),
                "feesUsd": round(float(pf.get("feesUsd") or 0), 2),
                "pnlUsd": round(float(pf.get("pnlUsd") or 0), 2),
                "depositUsd": round(float(pf.get("depositUsd") or 0), 2),
                "walletUsd": round(float(w_usd or 0), 2),
                "quote": b.get("usdc"), "quoteSymbol": b.get("quoteSymbol") or chains.CHAINS[cid]["defaultQuote"],
                "native": b.get("hype"), "nativeSymbol": b.get("nativeSymbol") or chains.CHAINS[cid]["nativeSymbol"],
            }
        except Exception as exc:
            backlog.error("ringkasan semua chain", cid, exc)
            return cid, {"name": chains.CHAINS[cid]["name"], "short": chains.CHAINS[cid]["short"],
                         "count": 0, "netUsd": 0, "feesUsd": 0, "pnlUsd": 0, "depositUsd": 0, "walletUsd": 0, "error": str(exc)[:120]}

    with concurrent.futures.ThreadPoolExecutor(max_workers=len(chains.ALL_CHAINS)) as ex:
        for cid, info in ex.map(_one, chains.ALL_CHAINS):
            # `byChain` is the original four. Chains added later sit in `moreChains`; the totals count all.
            (by_chain if cid in chains.CHAIN_ORDER else more)[cid] = info
            tot_net += float(info.get("netUsd") or 0)
            tot_fees += float(info.get("feesUsd") or 0)
            tot_pnl += float(info.get("pnlUsd") or 0)
            tot_dep += float(info.get("depositUsd") or 0)
            tot_wallet += float(info.get("walletUsd") or 0)
            tot_pos += int(info.get("count") or 0)

    tot_cap = tot_net + tot_wallet
    return {
        "t": time.time(),
        "totalNetUsd": round(tot_net, 2),
        "totalFeesUsd": round(tot_fees, 2),
        "totalPnlUsd": round(tot_pnl, 2),
        "totalDepositUsd": round(tot_dep, 2),
        "totalWalletUsd": round(tot_wallet, 2),
        "deployedPct": round(tot_net / tot_cap * 100, 1) if tot_cap > 0 else 0.0,
        "totalPnlPct": round(tot_pnl / tot_dep * 100, 2) if tot_dep else None,
        "totalPosCount": tot_pos,
        "byChain": by_chain,
        "moreChains": more,
    }


_pause_lock = threading.Lock()


# ---------------------------------------------------------------- paper arena ----
# Read-only next to the trade path: everything here works from caches, runs on its own threads and
# swallows its own errors, so a paper problem can never change a real trade's result.
_ARENA_LOCK = threading.Lock()
_ARENA: dict[str, object] = {}
CLOSE_ACTIONS = ("close", "closeswap", "reenter", "flip")


def get_arena() -> paper_arena.Arena:
    with _ARENA_LOCK:
        slot = _ARENA
        if slot.get("dir") != DATA:
            slot.update(dir=DATA, arena=paper_arena.Arena(DATA), paths=paper_arena.PathRecorder(DATA))
        return slot["arena"]


def get_paths() -> paper_arena.PathRecorder:
    get_arena()
    return _ARENA["paths"]


def _cached_pool_row(cid: str, pool: str) -> tuple[dict | None, float | None]:
    """(pool row, native coin price) from memory only."""
    with _CACHE_LOCK:
        data = _POOL_CACHE.get(cid) or {}
    want = str(pool or "").lower()
    row = next((r for r in data.get("rows") or [] if str(r.get("pool") or "").lower() == want), None) if want else None
    return row, paper_arena.num(data.get("bnbUsd") or data.get("solUsd") or data.get("ethUsd") or data.get("hypeUsd"))


def _paper_facts(cid: str, pool: str, hint: dict | None = None) -> dict | None:
    """Pool facts for paper math. The server's own row wins; a search result the cache does not hold
    may be described by the browser (`hint`), since nothing here can move money."""
    row, native = _cached_pool_row(cid, pool)
    if row is None and isinstance(hint, dict) and str(hint.get("pool") or "").lower() == str(pool).lower():
        row = hint
    return paper_arena.pool_facts(cid, row, native) if row and row.get("pool") else None


def _position_row(cid: str, params: dict) -> tuple[dict | None, dict | None, str]:
    """(position, portfolio snapshot, wallet) for a close, from the portfolio cache only."""
    wallet = str(params.get("wallet") or ADAPTERS[cid].wallet_from_env() or "").strip().lower()
    with _CACHE_LOCK:
        keys = [f"{cid}:{wallet}"] if wallet else [k for k in _PF_CACHE if k.startswith(cid + ":")]
        found = [(k, _PF_CACHE[k]) for k in keys if k in _PF_CACHE]
    if len(found) != 1:
        return None, None, wallet
    key, pf = found[0]
    gid, ids = str(params.get("id") or ""), {str(x) for x in params.get("ids") or []}
    rows = pf.get("rows") or []
    row = next((r for r in rows if gid and str(r.get("id")) == gid), None)
    if row is None and ids:
        row = next((r for r in rows if ids <= {str(p.get("tokenId")) for p in r.get("positions") or []}), None)
    return row, pf, key.split(":", 1)[1]


def _close_snapshot(cid: str, params: dict) -> dict:
    """What the position was worth in the last portfolio read BEFORE this close.

    A mark, not the settled result: it leaves out the close's own gas, swap loss and any price move
    since the read. `pnlBasis` says so on every row and `markAgeSec` says how old the read was.
    """
    try:
        row, pf, wallet = _position_row(cid, params)
        if row is None:
            return {}
        n = paper_arena.num
        out = {k: n(row.get(k)) for k in ("depositUsd", "pnlUsd", "pnlPct", "heldHours", "feesUsd")}
        if out["pnlUsd"] is None and out["pnlPct"] is None:
            return {}
        out.update(pnlBasis="pre_close_mtm", token=row.get("token"), lpFeePct=n(row.get("lpFeePct")),
                   markAgeSec=round(max(0.0, time.time() - n(pf.get("t"), 0.0))) if pf.get("t") else None)
        path = get_paths().path(cid, wallet, str(row.get("id")))
        if path:
            out["pricePath"] = path
        return {k: v for k, v in out.items() if v is not None}
    except Exception:
        return {}


def _trade_setup(cid: str, action: str, params: dict) -> dict:
    """The range you opened, in the arena's words (distances below spot)."""
    n = paper_arena.num
    if action == "tight-open":
        return {"kind": "tight", "widthPct": n(params.get("widthPct"), 2.0)}
    pos = load_chain_config(cid)["position"]
    top = n(params.get("top"), n(pos["rangeTopPct"], 0.0))
    return {"kind": "ladder", "slices": int(n(params.get("slices"), 0) or pos["ladderSlices"]),
            # BNB reads `top` as a signed percent from spot, the other chains as a distance below it.
            "top": max(0.0, -top if cid == "bnb" else top), "bottom": abs(n(params.get("bottom"), 0) or pos["rangeBottomPct"])}


def _arena_before_trade(cid: str, action: str, params: dict) -> list[str]:
    """Position ids of a close, looked up while the portfolio cache still knows the position."""
    try:
        if action not in CLOSE_ACTIONS:
            return []
        ids = [str(x) for x in params.get("ids") or []]
        if not ids:
            row, _, _ = _position_row(cid, params)
            ids = [str(p.get("tokenId")) for p in (row or {}).get("positions") or []]
        return ids
    except Exception:
        return []


def _found_pool(cid: str, pool: str) -> dict | None:
    """A pool the list does not hold, looked up by its address. None when it is already in the list."""
    if _cached_pool_row(cid, pool)[0] is not None or cid not in ("solana", "bnb", *INK_LIKE):
        return None
    search = {"solana": engines.solana_search, "bnb": engines.bnb_search, **{c: e.search for c, e in INK_LIKE.items()}}[cid]
    return next((r for r in search(pool, [], load_chain_config(cid)) if str(r.get("pool")).lower() == pool.lower()), None)


def race_wallet(cid: str, body: dict) -> dict:
    """One tap in the wallet finder: that wallet's last range against the TA strategies, on paper."""
    wallet = str(body.get("wallet") or "")
    opens = wallet_copy.last_opens(DATA, cid, wallet)
    if not opens:
        raise ValueError("Belum ada posisi wallet ini yang range-nya kebaca.")
    arena = get_arena()
    if not arena.feed.enabled:
        raise ValueError("Mode offline: candle nggak bisa diambil, race nggak dimulai.")
    pools = list(dict.fromkeys(o["pool"] for o in opens))
    pools.sort(key=lambda p: _cached_pool_row(cid, p)[0] is None)            # stable: known pools first, then newest
    for i, pool in enumerate(pools):
        facts = _paper_facts(cid, pool, _found_pool(cid, pool) if i < 3 else None)
        if facts is None:
            continue
        got = next(o for o in opens if o["pool"] == pool)
        setup = {**got["setup"], "name": f"Wallet {wallet[:6]}…{wallet[-4:]}"}
        liq = paper_arena.active_liquidity(cid, _cached_pool_row(cid, pool)[0] or {}, engines)
        return {"ok": True, **arena.launch(facts, body.get("usd") or 500, setup=setup, source="wallet", link={"wallet": wallet}, onchain_liq=liq),
                "symbol": facts["symbol"], "lo": setup["lo"], "hi": setup["hi"], "slices": setup["slices"], "approx": got["approx"], "openedAt": got["ts"]}
    raise ValueError("Pool yang terakhir dipakai wallet ini nggak ada di daftar pool sekarang.")


def _arena_after_trade(cid: str, action: str, params: dict, result: dict, ids: list[str]) -> None:
    """Start or lock the shadow race for a finished action, on another thread, with copies."""
    try:
        if action not in ("open", "tight-open", *CLOSE_ACTIONS) or not isinstance(result, dict) or not result.get("ok"):
            return
        params = {k: params.get(k) for k in ("pool", "usd", "sol", "slices", "top", "bottom", "widthPct")}
        result = {k: result.get(k) for k in ("ok", "noop", "dryRun", "requiresAttention", "status", "positions")}

        def _run():
            try:
                arena, pool = get_arena(), str(params.get("pool") or "")
                needs_row = arena.feed.enabled and arena.settings["autoShadow"] and action in ("open", "tight-open", "reenter")
                facts = liq = setup = None
                if needs_row:
                    facts = _paper_facts(cid, pool, _found_pool(cid, pool))
                    liq = paper_arena.active_liquidity(cid, _cached_pool_row(cid, pool)[0] or {}, engines)
                    setup = _trade_setup(cid, action, params)
                usd = paper_arena.num(params.get("usd"))
                if usd is None and params.get("sol") and facts and facts.get("quoteUsd"):
                    usd = paper_arena.num(params["sol"], 0) * facts["quoteUsd"]
                arena.on_trade(cid, action, params, result, facts, setup, usd, ids, liq)
            except Exception as exc:
                print(f"[arena] {type(exc).__name__} after {action}", file=sys.stderr, flush=True)

        threading.Thread(target=_run, daemon=True, name=f"arena-{cid}-{action}").start()
    except Exception:
        pass


def _arena_loop() -> None:
    """Candle reads and paper marks. Its own thread: web requests only ever read what it stored."""
    while True:
        try:
            arena = get_arena()
            arena.tick()
            arena.wake.wait(60)
            arena.wake.clear()
        except Exception as exc:
            backlog.error("paper arena", None, exc)
            print(f"[arena] tick failed: {type(exc).__name__}", file=sys.stderr, flush=True)
            time.sleep(60)


def _path_loop() -> None:
    """Sample new real positions from the portfolio snapshots that are already in memory."""
    while True:
        time.sleep(60)
        try:
            with _CACHE_LOCK:
                snaps = list(_PF_CACHE.items())
            for key, pf in snaps:
                cid, wallet = key.split(":", 1)
                if wallet:
                    get_paths().observe(cid, wallet, pf)
        except Exception as exc:
            backlog.error("rekam harga posisi", None, exc)
            print(f"[paths] {type(exc).__name__}", file=sys.stderr, flush=True)


def _ta_for(cid: str, pool: str, hint: dict | None) -> tuple[dict, dict | None, dict | None]:
    """(status reply, analysis, facts). Never waits for the candle API."""
    facts = _paper_facts(cid, pool, hint)
    if facts is None:
        return {"ok": False, "status": "error", "error": "Pool belum ada di cache. Refresh daftar pool dulu."}, None, None
    got = get_arena().feed.get(cid, facts["pool"], facts["token"], "15m")
    head = {"status": got["status"], "retryIn": got["retryIn"], "stale": got["stale"], "candleAt": got["t"]}
    if not got["candles"]:
        msg = {"offline": "Mode offline: candle nggak diambil.", "rate_limited": "API candle lagi membatasi request.",
               "empty": "Pool ini belum punya candle.", "error": "Candle gagal diambil."}.get(got["status"])
        return {"ok": got["status"] == "loading", **head, **({"error": msg} if msg else {})}, None, facts
    ta = ta_range.analyze(got["candles"], time.time())
    if not ta["ok"]:
        return {"ok": False, **head, "status": "error", "error": ta["error"]}, None, facts
    if not facts["quoteUsd"] and facts["priceUsd"]:
        facts["quoteUsd"] = facts["priceUsd"] / ta["spot"]
    day = [c for c in ta_range.aggregate(got["candles"], 3600) if c["t"] >= time.time() - 25 * 3600]
    vols = sorted([c["v"] for c in day] + [0.0] * max(0, 24 - len(day)))
    ta["volUsdHour"] = vols[len(vols) // 2] * (facts["quoteUsd"] or 0)     # median hour: one spike cannot set it
    return {"ok": True, **head}, ta, facts


def ta_view(cid: str, pool: str, hint: dict | None, usd: float) -> dict:
    head, ta, facts = _ta_for(cid, pool, hint)
    if ta is None:
        return head
    ladders = paper_arena.strategies_for(ta, facts, usd, None)
    try:
        apply = {"ok": True, **ta_range.ladder_params(cid, ta["bottomPct"], ta["topPct"], 3)}
    except ValueError as exc:
        apply = {"ok": False, "error": str(exc)}
    return {**head, "chain": cid, "ta": ta, "strategies": ladders, "apply": apply}


def range_view(cid: str, q: dict) -> dict:
    """Measured ladder bottoms for the open form. Never waits for the candle API."""
    n = paper_arena.num
    bottom, top, slices = n(q.get("bottom")), n(q.get("top"), 0.0), int(n(q.get("slices"), 5))
    loss = range_bench.ladder_loss(top, bottom, slices) if bottom is not None else None
    facts = _paper_facts(cid, str(q.get("pool") or ""), q)
    if facts is None:
        return {"ok": False, "status": "error", "lossPct": loss, "error": "Pool belum ada di cache. Refresh daftar pool dulu."}
    got = get_arena().feed.get(cid, facts["pool"], facts["token"], "1h")
    head = {"status": got["status"], "retryIn": got["retryIn"], "stale": got["stale"], "candleAt": got["t"], "lossPct": loss}
    if not got["candles"]:
        msg = {"offline": "Mode offline: data harga nggak diambil.", "rate_limited": "API harga lagi membatasi request.",
               "empty": "Pool ini belum punya data harga.", "error": "Data harga gagal diambil."}.get(got["status"])
        return {"ok": False, **head, **({"error": msg} if msg else {})}
    with _CACHE_LOCK:
        rows = list((_POOL_CACHE.get(cid) or {}).get("rows") or [])
    row = _cached_pool_row(cid, facts["pool"])[0] or {}
    change = lambda r: n((r.get("chg") or {}).get("24h"))  # noqa: E731
    peers = [x for x in map(change, rows) if x is not None]
    return {**head, **range_bench.measure(got["candles"], time.time(), abs(bottom) if bottom is not None else None, peers, change(row))}


def payoff_view(cid: str, body: dict) -> dict:
    n = paper_arena.num
    usd, hours, count = n(body.get("usd"), 500.0), n(body.get("hours"), 24.0), int(n(body.get("slices"), 1))
    if not 1 <= usd <= 10_000_000 or not 1 <= count <= 5:
        raise ValueError("modal atau jumlah slice di luar batas")
    head, ta, facts = _ta_for(cid, str(body.get("pool") or ""), body.get("row"))
    if ta is None:
        return head
    grid, width = ta_range.grid_ratio(facts["tickSpacing"], facts["binStep"], facts["feePct"]), n(body.get("widthPct"))
    if width is not None and not 0.2 <= width <= 95:
        raise ValueError("lebar range harus 0.2% sampai 95%")
    if body.get("shape") == "bid":
        slices = ta_range.ladder_slices(0, width or -ta["bottomPct"], count, usd, grid=grid, bin_step=facts["binStep"])
    else:
        k = (width or -ta["bottomPct"]) / -ta["bottomPct"]
        scaled = {**ta, "atrPct": ta["atrPct"] * k, "bottomPct": ta["bottomPct"] * k, "topPct": ta["topPct"] * k}
        slices = ta_range.build_ladders(scaled, usd, grid=grid, bin_step=facts["binStep"])[count - 1]["slices"]
    core = ta_range.build_ladders(ta, usd, grid=grid, bin_step=facts["binStep"])[0]["slices"][0]
    arena = get_arena()
    gas = payoff.gas_table(cid, facts["nativeUsd"], arena.settings["gas"].get(cid))
    sim = payoff.simulate(slices, hours=hours, vol_usd_hour=ta["volUsdHour"], sigma_hour=ta["sigmaHour"], fee_pct=facts["feePct"],
                          protocol_cut=facts["protocolCut"], tvl_usd=facts["tvlUsd"], gas=gas,
                          pool_liq=payoff.pool_density(facts["tvlUsd"], core), stop_loss_pct=n(body.get("stopLossPct")))
    lo, hi = ta_range.envelope(slices)
    try:
        apply = {"ok": True, **ta_range.ladder_params(cid, lo, hi, count)}
    except ValueError as exc:
        apply = {"ok": False, "error": str(exc)}
    return {**head, "ta": ta, "slices": slices, "loPct": lo, "hiPct": hi, "openable": ta_range.openable(slices),
            "sim": sim, "gas": gas, "apply": apply}


def arena_post(cid: str, path: str, body: dict) -> dict:
    arena = get_arena()
    if path == "/api/paper-arena/settings":
        return {"ok": True, "settings": arena.set_settings(body)}
    if path == "/api/paper-arena/close":
        return arena.close(str(body.get("id") or ""))
    if path == "/api/paper-arena/wallet":
        return race_wallet(cid, body)
    if path == "/api/paper-arena/launch":
        pool = str(body.get("pool") or "")
        facts = _paper_facts(cid, pool, body.get("row"))
        if facts is None:
            raise ValueError("Pool belum ada di cache. Refresh daftar pool dulu.")
        raw = body.get("setup")
        setup = None
        if isinstance(raw, dict):
            n = paper_arena.num
            setup = {"kind": "ladder", "slices": int(n(raw.get("slices"), 5)), "top": abs(n(raw.get("top"), 0.0)), "bottom": abs(n(raw.get("bottom"), 60.0))}
        liq = paper_arena.active_liquidity(cid, _cached_pool_row(cid, pool)[0] or {}, engines)
        return {"ok": True, **arena.launch(facts, body.get("usd"), setup=setup, onchain_liq=liq)}
    raise ValueError("unknown arena action")


def set_auto_pause(value):
    with _pause_lock:
        before = cockpit.paused(DATA)
        result = cockpit.pause(DATA, value)
        if before != result["paused"]:
            notify.critical("global", "all", {"status": "paused" if value else "resumed",
                                              "operationId": uuid.uuid4().hex})
        return result


def _alert(chain_id: str, position, result: dict) -> bool:
    own = {"ink": ink_alerts, "xlayer": xlayer_alerts}.get(chain_id)
    return own.critical(position, result) if own else notify.critical(chain_id, position, result)


def run_trade_action(chain_id: str, action: str, params: dict, *, decision=None) -> dict:
    init_runtime()
    if chain_id not in chains.CHAINS:
        return {"ok": False, "error": "Invalid chain"}
    heard, result = backlog.begin(DATA, chain_id, action, params, practice_mode()), None
    try:
        result = _run_trade_action(chain_id, action, params, decision)
        return result
    except Exception as exc:
        backlog.exception(exc)
        raise
    finally:
        backlog.end(heard, result)


def _reopen_gap(raw: dict | None) -> str:
    """After a reenter that stopped halfway: how much SOL is back in the pool and how much is not."""
    try:
        opened, ask = raw.get("opened") or {}, float(raw.get("reopenSol") or 0)
        rows = opened.get("results") or []
        done = sum(float(r["sol"]) for r in rows if r.get("ok") is True)
        unsure = sum(float(r["sol"]) for r in rows if r.get("ok") is not True and r.get("signature"))
        idle = ask - done - unsure
        if raw.get("ok") or opened.get("ok") or not ask > 0 or not (done >= 0 and unsure >= 0 and idle > -1e-6):
            return ""
        parts = [f"Dari {ask:.2f} SOL, yang pasti kebuka lagi {done:.2f} SOL."]
        if unsure > 0:
            parts.append(f"{unsure:.2f} SOL masih dicek.")
        if idle > 0.005:
            parts.append(f"{idle:.2f} SOL belum dikirim, jadi masih di wallet.")
        return " ".join(parts)
    except (AttributeError, KeyError, TypeError, ValueError):
        return ""


def _limit_refusal(action: str, params: dict) -> dict | None:
    """The owner's total limits. Costs nothing while they are off."""
    rules = limits.load(DATA)
    if not any(rules.values()) or action not in ("open", "tight-open", "reenter", "flip"):
        return None
    with _CACHE_LOCK:
        kept = {k: v for k, v in _PF_CACHE.items() if isinstance(v, dict)}
    deployed = 0.0
    for cid in chains.ALL_CHAINS:
        wallet = str(ADAPTERS[cid].wallet_from_env() or "")
        pf = kept.get(f"{cid}:{wallet.lower()}") or (_jload(DATA / cid / "pf_cache.json", {}) or {}).get("data") or {}
        deployed += sum(paper_arena.num(r.get("valueUsd"), 0.0) or 0.0 for r in pf.get("rows") or [])
    return limits.refusal(rules, action, params, deployed, cashbook.today(DATA))


def _cash_before(cid: str, action: str, params: dict) -> dict:
    """What cashbook.note needs about the position, read before the trade empties the portfolio cache."""
    try:
        row, pf, _ = _position_row(cid, params)
        strategy = ""
        if action in ("open", "tight-open"):
            s = _trade_setup(cid, action, params)
            strategy = f"Tight {s['widthPct']:g}%" if s["kind"] == "tight" else f"Ladder {s['top']:g} sampai -{s['bottom']:g}%"
            row = {k: v for k, v in (row or {}).items() if k in ("token", "symbol", "pool", "priceUsd", "tokenUsd", "rewards")}
        pool_row, native = _cached_pool_row(cid, str(params.get("pool") or (row or {}).get("pool") or ""))
        row = {**{k: (pool_row or {}).get(k) for k in ("token", "symbol", "pool", "priceUsd")}, **{k: v for k, v in (row or {}).items() if v is not None}}
        if pf is None:
            with _CACHE_LOCK:
                pf = next((v for k, v in _PF_CACHE.items() if k.startswith(cid + ":")), None)
        px = {"ethUsd": next((v for k in ("ethUsd", "solUsd", "bnbUsd") if (v := (pf or {}).get(k))), None) or native}
        return {"wallet": str(params.get("wallet") or ADAPTERS[cid].wallet_from_env() or "").strip(), "row": row, "pf": px,
                "strategy": strategy or str((row or {}).get("kind") or "")}
    except Exception as exc:                             # bookkeeping never stops a trade
        backlog.error("siapin jurnal bersih", cid, exc)
        return {}


def _cash_after(cid: str, action: str, params: dict, result: dict, before: dict) -> None:
    try:
        cashbook.note(DATA, cid, action, params, result, **before)
    except Exception as exc:
        backlog.error("tulis jurnal bersih", cid, exc)


def _cash_read(cid: str, method: str, args: list):
    if engines._offline():
        raise ValueError("Offline")
    if cid == "solana":
        return lptape._evm_rpc_try([lptape._solana_rpc_url()], method, args, timeout=12.0)
    return pending_open._evm_read(cid, method, args)


def _cash_logs(cid: str, address: str, topics: list, start: int, end: int) -> list[dict]:
    if cid in INK_LIKE:
        return lptape._evm_get_logs_chunked(lptape._ink_rpcs(cid), address, topics, start, end, chunk=chains.CHAINS[cid].get("logSpan", 10000))
    urls = [u for u in dict.fromkeys([(os.environ.get(chains.CHAINS[cid]["envRpc"]) or "").strip(), *rpc_switch._public(cid)]) if u]
    return lptape._evm_get_logs_chunked(urls, address, topics, start, end, chunk=10000)


_CASH_FOUND: list[dict] = []


def _cash_seen(cid: str, wallet: str, pf: dict) -> None:
    try:
        if practice_mode() or engines._offline() or wallet.lower() != str(ADAPTERS[cid].wallet_from_env() or "").lower():
            return
        _CASH_FOUND.extend(cashbook.seen(DATA, cid, wallet, pf))
    except Exception as exc:
        backlog.error("cek posisi yang ditutup di luar", cid, exc)


def _closed_positions(scope: str, refresh: bool = False) -> tuple[list[dict], list[dict]]:
    """Closed positions for Review and its CSV. New ones are looked up in the background."""
    ids = [c for c in chains.ALL_CHAINS if scope in ("all", c)]
    wallets = {c: str(ADAPTERS[c].wallet_from_env() or "").strip() for c in ids}
    if refresh and not engines._offline():
        for cid, wallet in wallets.items():
            closed_history.refresh(DATA, cid, wallet)
    return closed_history.rows(DATA, wallets)


def _cash_loop() -> None:
    while True:
        time.sleep(30)
        try:
            if engines._offline():
                continue
            while _CASH_FOUND:
                cashbook.record_outside(DATA, [_CASH_FOUND.pop(0)], _cash_read, _cash_logs)
            cashbook.settle(DATA, _cash_read)
        except Exception as exc:
            backlog.error("baca uang masuk dan keluar", None, exc)


def _run_trade_action(chain_id: str, action: str, params: dict, decision) -> dict:
    stop = _limit_refusal(action, params)
    if stop:
        return stop
    arena_ids = _arena_before_trade(chain_id, action, params)
    if practice_mode():
        res = _dispatch(chain_id, action, params)
        _arena_after_trade(chain_id, action, params, res, arena_ids)
        return res
    cash = _cash_before(chain_id, action, params)
    seen: dict = {}
    def execute():
        if params.get("_auto") and cockpit.paused(DATA):
            return dict(ok=False, sent=False, retryable=True, notReady=True, error="Auto paused")
        if params.get("_auto") or action in ("open", "tight-open", "reenter", "flip", "auto"):
            pool = params.get("pool")
            if not pool and params.get("id") and action in ("flip", "reenter"):
                try:
                    wallet = ADAPTERS[chain_id].wallet_from_env()
                    pf = get_portfolio(chain_id, wallet, force=True)
                    pool = next(r["pool"] for r in pf["rows"] if r["id"] == params["id"])
                    params["pool"] = pool
                except Exception:
                    return preflight.rejected("missing_pool")
            with preflight.watch_build(chain_id):
                refusal = {"ink": ink_preflight, "xlayer": xlayer_preflight}.get(chain_id, preflight).gate(chain_id, pool, decision)
                if refusal:
                    return refusal
                if params.get("_auto") and cockpit.paused(DATA):
                    return preflight.rejected("auto_paused")
                res = seen["result"] = _dispatch(chain_id, action, params)
                if chain_id == "solana" and action == "reenter" and not params.get("_auto") and engines.reenter_again(res):
                    backlog.step(backlog.current(), "Harga atau waktunya lewat, belum ada yang dikirim. Diulang sekali dari harga sekarang…")
                    refusal = preflight.gate(chain_id, pool)
                    if refusal:
                        return refusal
                    res = seen["result"] = _dispatch(chain_id, action, params)
        else:
            res = _dispatch(chain_id, action, params)
        if action == "claim" and params.get("_convert") and res.get("ok") and not res.get("dryRun") and not res.get("noop"):
            token = str(params.get("token") or "")
            raw = (res.get("received") or {}).get(token.lower() if chain_id != "solana" else token)
            if not token or raw is None or not str(raw).isdigit():
                return _partial_claim(res, {"error": "Claim proceeds unverified"})
            if int(raw):
                sale = _dispatch(chain_id, "swap", {**params, "_raw": str(raw)})
                if not sale.get("ok") or sale.get("left") and int(sale["left"]):
                    return _partial_claim(res, sale)
                res["swap"] = sale
        return res
    try:
        waiting = pending_open.refusal(DATA, chain_id, action, params)
        result = waiting or execution.guarded(DATA, chain_id, action, params, backlog.watch(execute))
    except Exception as exc:
        backlog.exception(exc)
        # An unreadable trace or failed final write cannot prove non-submission.
        problems.record(f"trade {action}", exc, chain=chain_id)
        result = execution.unknown(action)
    if chain_id == "solana" and action == "reenter" and not result.get("ok"):
        gap = _reopen_gap(seen.get("result"))
        if gap:                                    # the stored record keeps no amounts, so say it here
            result["error"] = f"{result.get('error') or 'Re-entry belum selesai.'} {gap}"
            try:
                notify.send(f"[SOL] Re-entry {str(params.get('symbol') or '')[:20]} belum lengkap. {gap}")
            except Exception as exc:
                backlog.error("kirim notifikasi", chain_id, exc)
    if not result.get("ok"):
        # Refused, locked, expired and unknown outcomes all end here, also when no step was ever logged.
        problems.record(f"trade {action} result", result.get("error") or result.get("status") or "failed", chain=chain_id,
                        status=result.get("status"), stage=result.get("stage"), reason=result.get("reason"),
                        operation=result.get("operationId"), auto="yes" if params.get("_auto") else "no")
    if result.get("requiresAttention") or result.get("status") in ("partial", "confirmation_unknown"):
        # A partial close can invalidate the portfolio even when the action
        # returned an error. Keep the execution interlock intact.
        with _CACHE_LOCK:
            for key in list(_PF_CACHE):
                if key.startswith(chain_id + ":"):
                    del _PF_CACHE[key]
        _alert(chain_id, result.get("id") or params.get("id"), result)
    _cash_after(chain_id, action, params, result, cash)
    _new_position(chain_id, action, params, result)
    _wish_rule(chain_id, action, params, result)
    _arena_after_trade(chain_id, action, params, result, arena_ids)
    return result


def _new_position(cid: str, action: str, params: dict, result: dict) -> None:
    """A new position starts with every auto rule off, and never with the PnL peak of the one before.

    Solana and RH key a rule by pool, so the id stays the same when a position is replaced.
    For its own trades the auto check does this itself, and keeps the rule when a half-done one needs a look.
    """
    try:
        if result.get("dryRun") or result.get("noop"):
            return
        moved = action in ("reenter", "flip") and (result.get("ok") or result.get("sent") or result.get("requiresAttention"))
        if not moved and not (result.get("ok") and action in ("open", "close", "closeswap")):
            return
        pool = str(params.get("pool") or "")
        for gid in {str(params.get("id") or ""), str(result.get("newId") or ""),
                    *([f"sol-{pool[:10]}", f"rh-{pool[:10]}"] if pool else [])} - {""}:
            STORES[cid].patch(gid, {"peakPnlPct": None, "trailStopPct": None})
            if not params.get("_auto") and (moved or action == "open"):
                STORES[cid].turn_off(gid)
    except Exception as exc:                             # the trade itself is already done
        backlog.error("matiin auto posisi baru", cid, exc)


_wish_lock = threading.Lock()


def _wish_rule(cid: str, action: str, params: dict, result: dict) -> None:
    """The rules picked in the open form. The position gets them once the portfolio shows it (_grant_rules)."""
    if not result.get("ok") or result.get("dryRun") or result.get("noop"):
        return
    try:
        path = DATA / cid / "auto_wishes.json"
        if cid in ("rh", "solana") and action in ("open", "close", "closeswap") and path.is_file():
            with _wish_lock:                             # the id is the pool here: an old wish must not reach the next position
                _jsave(path, [w for w in _jload(path, []) if w["pool"].lower() != str(params.get("pool") or "").lower()])
        if action not in ("open", "tight-open"):
            return
        preset = AUTO_PRESETS.get(str(params.get("autoPreset") or ""))
        rule = {k: v for k, v in (preset or params.get("rule") or {}).items() if k != "label"}
        if auto.is_empty(auto.clean_rule(rule)):
            return
        with _wish_lock:
            wishes = [w for w in _jload(path, []) if time.time() - w["t"] < 86400]
            wishes.append({"t": time.time(), "rule": rule, "pool": str(params.get("pool") or ""), "symbol": params.get("symbol"),
                           "ids": [str(x) for x in result.get("positions") or []], "wallet": str(ADAPTERS[cid].wallet_from_env() or "").lower()})
            _jsave(path, wishes)
        result["ruleArmed"] = True
    except Exception as exc:
        backlog.error("pasang auto posisi baru", cid, exc)
        result["ruleError"] = "Rule auto nggak kepasang. Pasang dari tombol Auto di posisinya."


def _grant_rules(cid: str, wallet: str, pf: dict) -> None:
    path = DATA / cid / "auto_wishes.json"
    if not path.is_file():
        return
    try:
        with _wish_lock:
            wishes, left = _jload(path, []), []
            for w in wishes:
                row = next((r for r in pf.get("rows") or [] if str(r.get("pool") or "").lower() == w["pool"].lower()
                            and (not w["ids"] or set(w["ids"]) & {str(p.get("tokenId")) for p in r.get("positions") or []}
                                 or str(r.get("id")) in (f"sol-{w['pool'][:10]}", f"rh-{w['pool'][:10]}"))), None)
                if w["wallet"] != wallet.lower() or row is None:
                    if time.time() - w["t"] < 86400:
                        left.append(w)
                    continue
                STORES[cid].set_rule(str(row["id"]), w["rule"], {"pool": row.get("pool"), "symbol": row.get("symbol") or w["symbol"]}, time.time())
            if left != wishes:
                _jsave(path, left)
    except Exception as exc:
        backlog.error("pasang auto posisi baru", cid, exc)


def _partial_claim(claim, sale):
    return dict(ok=False, status="partial", sent=True, requiresAttention=True,
                completedStages=["claim"], stage="swap", claim=claim, swap=sale,
                error="Claim confirmed. Verify conversion before continuing.")


def _dispatch(chain_id, action, params):
    cid = chain_id
    ad = ADAPTERS[cid]
    cfg = load_chain_config(cid)
    prac = practice_mode()
    wallet = str(params.get("wallet") or ad.wallet_from_env() or "").strip()
    sym = params.get("symbol") or params.get("token") or params.get("pool") or ""
    title = f"[{ad.meta['short']}] {action} {str(sym)[:16]}".strip()
    if cid == "solana" and execution.operation_id.get():
        title += " · #" + execution.operation_id.get()[:8]
    snap = _close_snapshot(cid, params) if action in ("close", "closeswap") else {}
    aid = feed.start(cid, action, title, symbol=str(sym) or None, auto_=bool(params.get("_auto")), practice=prac)
    heard = backlog.current()

    def _on_step(m, hash_=None, ok=None):
        feed.step(aid, m, hash_=hash_, ok=ok)
        backlog.step(heard, m, hash_, ok)
    try:
        if cid == "elysium":
            res = engines.execute_elysium(action, params, wallet, cfg, STORES["elysium"], on_step=_on_step)
        elif cid == "rh":
            res = engines.execute_rh(action, params, wallet, cfg, on_step=_on_step)
        elif cid == "solana":
            res = engines.execute_solana(action, params, wallet, cfg, on_step=_on_step)
        elif cid == "bnb":
            res = engines.execute_bnb(action, params, wallet, cfg, on_step=_on_step)
        elif cid in INK_LIKE:
            res = INK_LIKE[cid].execute(action, params, wallet, cfg, on_step=_on_step)
        else:
            res = ad.execute(action, params, wallet, cfg, prac, on_step=_on_step)
        if not prac and res.get("ok") and not res.get("dryRun") and not res.get("noop"):
            if action in ("reenter","flip","open","tight-open") and not (
                    res.get("positions") or res.get("newId") or res.get("results") or res.get("opened")):
                res = execution.unknown(action)
        if not prac:
            preflight.observe(cid, res)
        status = "simulated" if res.get("dryRun") else ("done" if res.get("ok") else "failed")
        feed.finish(aid, status, res)
        if res.get("ok") and not res.get("dryRun"):
            with _CACHE_LOCK:
                for k in [k for k in _PF_CACHE if k.startswith(f"{cid}:")]:
                    _PF_CACHE.pop(k, None)
            if action in ("close", "closeswap"):
                # The close is already confirmed: a full disk or a bad row must not report it as unknown.
                try:
                    sent = {k: params.get(k) for k in ("depositUsd", "pnlUsd", "pnlPct", "heldHours")}
                    if sent["pnlUsd"] is not None or sent["pnlPct"] is not None:
                        snap = {}                    # the caller supplied its own figures
                    journal.record(DATA, {
                        "ts": time.time(), "chain": cid, "symbol": params.get("symbol"),
                        "pool": params.get("pool"), "how": action, "auto": bool(params.get("_auto")),
                        **sent, **snap,
                    })
                except Exception as exc:
                    backlog.error("tulis journal", cid, exc)
                    print(f"[journal] {type(exc).__name__}: row not written", file=sys.stderr, flush=True)
        return res
    except Exception as exc:
        backlog.exception(exc)
        if not prac and getattr(exc, "rpc", True):
            preflight.observe(cid, exc)
        problems.record(f"trade {action}", exc, chain=cid)
        err = execution.unknown(action)
        feed.finish(aid, "failed", err)
        return err


_TRADE_JOBS_LOCK = threading.Lock()
_TRADE_JOBS: dict[str, dict] = {}


def start_trade_job(chain_id: str, action: str, params: dict) -> dict:
    """Run a trade action in a background thread and return a pollable jobId immediately."""
    job_id = uuid.uuid4().hex[:12]
    job = {
        "id": job_id,
        "chain": chain_id,
        "action": action,
        "status": "running",
        "startedAt": time.time(),
        "finishedAt": None,
        "result": None,
    }
    with _TRADE_JOBS_LOCK:
        _TRADE_JOBS[job_id] = job
        if len(_TRADE_JOBS) > 100:
            oldest = sorted(_TRADE_JOBS.values(), key=lambda j: j["startedAt"])[:20]
            for old in oldest:
                if old["status"] != "running":
                    _TRADE_JOBS.pop(old["id"], None)

    clean_params = {k: v for k, v in (params or {}).items() if k != "async"}

    def _run() -> None:
        try:
            res = run_trade_action(chain_id, action, clean_params)
        except Exception as exc:
            backlog.error(f"trade {action}", chain_id, exc)
            res = execution.unknown(action)
            _alert(chain_id, clean_params.get("id"), res)
        with _TRADE_JOBS_LOCK:
            job["result"] = res if isinstance(res, dict) else {"ok": False, "error": "invalid result"}
            job["status"] = "done"
            job["finishedAt"] = time.time()

    threading.Thread(target=_run, daemon=True, name=f"trade-{chain_id}-{action}-{job_id[:6]}").start()
    return {"ok": True, "pending": True, "jobId": job_id, "chain": chain_id, "action": action}


def get_trade_job(job_id: str) -> dict:
    """Return pending status or final result for an async trade job."""
    jid = str(job_id or "").strip()
    with _TRADE_JOBS_LOCK:
        job = _TRADE_JOBS.get(jid)
        if not job:
            return {"ok": False, "error": "job trade tidak ditemukan (server mungkin baru restart)"}
        if job["status"] == "running":
            return {"ok": True, "pending": True, "jobId": jid, "elapsed": round(time.time() - job["startedAt"], 1)}
        return dict(job["result"] or {"ok": False, "error": "hasil job kosong"})


def _resolve_auto_wallet(chain_id: str) -> tuple[str, bool]:
    """Resolve (wallet, key_ready) for auto loops across all 4 chains, including DLMM_PRIVATE_KEY and key-derived addresses."""
    ad = ADAPTERS[chain_id]
    w = ad.wallet_from_env()
    has_key = ad.key_configured()
    if chain_id == "solana":
        has_key = has_key or bool((os.environ.get("DLMM_PRIVATE_KEY") or os.environ.get("DLMM_KEYPAIR") or "").strip())
    if has_key and not w:
        try:
            if chain_id == "solana":
                from .adapters.solana import node as d_node
                tw = d_node.trade_wallet()
                w = str(tw.get("pubkey") or "").strip() if tw.get("ok") else ""
            elif chain_id == "elysium":
                from .adapters.elysium import node as e_node
                tw = e_node.trade_wallet()
                w = str(tw.get("address") or "").strip() if tw.get("ok") else ""
            elif chain_id == "rh":
                from .adapters.rh import node as r_node
                tw = r_node.trade_wallet()
                w = str(tw.get("address") or "").strip() if tw.get("ok") else ""
            elif chain_id == "bnb":
                tw = engines._run_bnb_node(["--action", "wallet"], timeout=20)
                w = str(tw.get("address") or "").strip() if tw.get("ok") else ""
            elif chain_id in INK_LIKE:
                tw = INK_LIKE[chain_id].run_ink(["--action", "wallet"], timeout=20)
                w = str(tw.get("address") or "").strip() if tw.get("ok") else ""
        except Exception:
            pass
    return w, has_key


# Refusals that say something about the connection, not about the price.
_NETWORK_REFUSALS = {"rpc_degraded", "rpc_429", "rpc_circuit_open", "rpc_unsynced", "stale_decision",
                     "stale_snapshot", "expired_before_signature"}


def _auto_cycle(chain_id: str, store, pf: dict, snapshot: dict, say=None, read_again=None) -> list[dict]:
    """One check of every rule. A network refusal keeps the time the price has already been out of
    range: the rule tries again at the next check instead of waiting for the whole hold time again."""
    held: dict[str, dict] = {}
    second: dict[str, dict] = {}

    def _reread(row):
        """The position once more, a few seconds later and from the chain."""
        fresh = read_again()
        found = next((r for r in fresh.get("rows") or [] if r.get("id") == row["id"]), None)
        if fresh.get("error") or fresh.get("stale") or fresh.get("degraded"):
            found = None
        if found is not None:
            # Two readings agree by now, so the clock of the pre-sign check starts when the second one was done.
            second[row["id"]] = {**fresh, "t": time.time()}
        return found, bool(fresh.get("partial") or fresh.get("error"))

    def _exec(action, rule, row, decision):
        act_map = {"exit": "closeswap", "reentry": "reenter", "flip": "flip", "claim": "claim"}
        asof = second.get(row["id"], snapshot) if decision.get("confirmed") else snapshot
        with rpc_switch.using(chain_id, int(decision.get("attempt") or 0)):
            res = run_trade_action(chain_id, act_map.get(action, action), {
                "id": row["id"], "pool": row.get("pool"), "symbol": row.get("symbol"),
                "ids": [p["tokenId"] for p in row.get("positions") or [] if "tokenId" in p],
                "to": decision.get("to"), "_auto": True,
                "_convert": decision.get("swapToken"), "token": row.get("token"),
            }, decision=asof)
        if res.get("notReady") and not res.get("sent") and res.get("reason") in _NETWORK_REFUSALS and rule.get("outSince"):
            held[row["id"]] = {"outSince": rule["outSince"], "outSide": rule.get("outSide")}
        return res

    done = auto.run_once(store, pf.get("rows") or [], bool(pf.get("partial") or pf.get("error")), time.time(), _exec, say=say,
                         reread=_reread if read_again else None)
    for gid, hold in held.items():
        rule = store.view()["rules"].get(gid) or {}
        if rule.get("status") == "armed" and not rule.get("outSince"):
            store.patch(gid, hold)
    return done


def _sell_leftovers(wallet: str) -> None:
    """Elysium: a close went through and its token did not sell. Try the sale again, as an ordinary guarded swap."""
    if practice_mode() or engines._offline():
        return
    eng = engines.ensure_elysium()
    if eng is None:
        return
    eng.use(load_chain_config("elysium"))
    sold = eng.retry_queued(lambda v: run_trade_action("elysium", "swap", {
        "token": v["token"], "pool": v["pool"], "symbol": v.get("symbol"), "wallet": wallet, "_raw": str(v["amount"]), "_auto": True,
        "operationId": f"leftover-{v['at']}-{v.get('tries') or 0}"}))
    for v in sold:
        rule = STORES["elysium"].view()["rules"].get(str(v.get("id"))) or {}
        if rule.get("status") == "attention":
            STORES["elysium"].patch(str(v["id"]), {"status": "done", "msg": "closed, token kejual di percobaan ulang", "fails": 0,
                                                   "trouble": None, "hit": None})


def _chain_auto_loop(chain_id: str) -> None:
    store = STORES[chain_id]
    store.recover(time.time())
    try:
        for item in cockpit.status(DATA, {chain_id: store}, practice_mode())["items"]:
            if item.get("requiresAttention"):
                _alert(chain_id, item.get("id"), item)
    except Exception:
        _alert(chain_id, None, execution.unknown("recovery"))
    while True:
        cfg = load_chain_config(chain_id)
        wait_s = max(30, int(float(cfg["web"].get("autoExitCheckMin", 1)) * 60))
        time.sleep(auto.next_wait(store, wait_s))
        try:
            if cockpit.paused(DATA):
                continue
            ad = ADAPTERS[chain_id]
            w, has_key = _resolve_auto_wallet(chain_id)
            if not w or not has_key:
                auto.cannot_watch(store, "wallet", time.time())
                continue
            tkey = f"auto:{chain_id}"
            feed.task_start(tkey, chain_id, "auto", f"[{ad.meta['short']}] Cek auto rules", detail="Evaluasi TP/SL/Trail/Claim…")
            try:
                read_started = time.time()
                try:
                    pf = get_portfolio(chain_id, w, force=True)
                except Exception:
                    auto.cannot_watch(store, "portfolio", time.time())
                    raise
                stamp = pf.get("t")
                decision_snapshot = {**pf, "t": min(read_started, stamp)
                                     if type(stamp) in (float, int) and 0 < stamp <= time.time() else 0}

                def read_again():
                    time.sleep(3)
                    return get_portfolio(chain_id, w, force=True)

                _auto_cycle(chain_id, store, pf, decision_snapshot, read_again=read_again,
                            say=lambda txt: notify.send(f"[{ad.meta['short']}] {txt}"))
            finally:
                feed.task_end(tkey)
            if chain_id == "elysium":                    # after the rules: a stop never waits for an old sale
                _sell_leftovers(w)
        except Exception as exc:
            backlog.error("auto exit", chain_id, exc)
            problems.record("auto rules", exc, chain=chain_id)
            print(f"[auto:{chain_id}] cycle failed", file=sys.stderr, flush=True)


class Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def log_message(self, fmt, *args):
        return

    def _is_local(self) -> bool:
        try:
            return ipaddress.ip_address((self.client_address or ("", 0))[0]).is_loopback
        except ValueError:
            return False

    def _refuse_outsider(self) -> bool:
        ip = (self.client_address or ("", 0))[0]
        if not is_allowed_address(ip):
            self._json({"ok": False, "error": "forbidden"}, 403)
            return True
        return False

    def _foreign_origin(self) -> bool:
        origin = self.headers.get("Origin")
        return bool(origin) and urllib.parse.urlsplit(origin).netloc != self.headers.get("Host")

    def _refuse_control(self, body: dict) -> str:
        """Why this request may not trade or change a rule, or "" when it may."""
        if self.headers.get("X-LP-Trade") != "1" or self._foreign_origin():
            return "Ditolak: bukan dari halaman terminal. Refresh halaman."
        if self._is_local():
            return ""
        pin = os.environ.get("LP_WEB_PIN", "")
        if not pin:
            return "Dari HP butuh PIN. Isi LP_WEB_PIN di .env Mac, lalu restart."
        return "" if hmac.compare_digest(pin.encode(), str(body.get("pin") or "").encode()) else "PIN salah"

    def _send(self, code: int, body: bytes, ctype: str) -> None:
        use_gz = len(body) > 2048 and "gzip" in (self.headers.get("Accept-Encoding") or "")
        if use_gz:
            body = gzip.compress(body, compresslevel=5)
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        if use_gz:
            self.send_header("Content-Encoding", "gzip")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        try:
            self.wfile.write(body)
        except (BrokenPipeError, ConnectionResetError):
            pass

    def _json(self, obj: dict, code: int = 200) -> None:
        self._send(code, json.dumps(obj, default=str).encode(), "application/json; charset=utf-8")

    def do_GET(self):
        if self._refuse_outsider():
            return
        u = urllib.parse.urlparse(self.path)
        q = {k: v[-1] for k, v in urllib.parse.parse_qs(u.query).items()}
        ch = _resolve_chain(q, self.headers)
        try:
            init_runtime()
            if u.path == "/api/execution":
                return self._json(cockpit.status(DATA, STORES, practice_mode()))
            if u.path == "/api/backlog":
                return self._json(backlog.view())
            if u.path == "/api/backlog/report":
                try:
                    return self._json({"ok": True, "text": backlog.report(q.get("id"), practice_mode(), VERSION + (f" ({UPDATE_NOTE})" if UPDATE_NOTE else ""))})
                except ValueError as exc:
                    return self._json({"ok": False, "error": str(exc)}, 404)
            if u.path.startswith("/api/pro/"):
                load_env(reload=True)
                return self._json(*dlmm_pro.handle("GET", u.path, q, DATA))
            if u.path == "/api/config":
                load_env(reload=True)
                cfg = load_chain_config(ch)
                ad = ADAPTERS[ch]
                w = ad.wallet_from_env()
                idx_status = {"pools": 0, "coverageHours": 1.0}
                if ch == "elysium":
                    eng = engines.ensure_elysium()
                    if eng and eng.STATE.get("book"):
                        idx_status = eng.STATE["book"].index_status()
                elif ch == "rh":
                    eng = engines.ensure_rh()
                    if eng and eng.STATE.get("book"):
                        idx_status = eng.STATE["book"].index_status()
                return self._json({
                    "chain": ch, "order": list(chains.CHAIN_ORDER), "chains": list(chains.ALL_CHAINS),
                    "cfg": cfg, "version": VERSION, "updateNote": UPDATE_NOTE, "executor": None,
                    "index": idx_status,
                    "maxPositionUsd": filters.max_position_usd(cfg), "rpc": {},
                    "practice": practice_mode(),
                    "presets": {k: v["label"] for k, v in AUTO_PRESETS.items()},
                    "trade": {
                        "enabled": ad.key_configured(), "wallet": w, "error": None,
                        "pin": bool(os.environ.get("LP_WEB_PIN")), "local": self._is_local(),
                        "practice": practice_mode(), "envCheck": None,
                    },
                    "wallet": w,
                })
            if u.path == "/api/overview":
                return self._json(get_overview(q.get("force") == "1"))
            if u.path == "/api/heartbeat":
                return self._json({"ok": True})
            if u.path == "/api/trade/job":
                return self._json(get_trade_job(q.get("id") or ""))
            if u.path == "/api/risk-roadmap":
                from .core import risk_roadmap
                atr_pct = float(q.get("atr_pct") or 4.0)
                regime = str(q.get("regime") or "normal")
                sleeve_usd = float(q.get("sleeve_usd") or 10000.0)
                stop_loss_pct = float(q.get("stop_loss_pct") or 10.0)
                max_risk_pct = float(q.get("max_risk_pct") or 1.5)
                return self._json({
                    "ok": True,
                    "range": risk_roadmap.suggest_range_width(atr_pct, regime=regime),
                    "sizing": risk_roadmap.size_position_with_stop(
                        sleeve_usd, stop_loss_pct, max_risk_pct=max_risk_pct
                    ),
                })
            if u.path == "/api/pools":
                return self._json(get_pools(ch, q.get("force") == "1"))
            if u.path == "/api/search":
                term = (q.get("q") or "").strip()
                if ch == "elysium":
                    eng = engines.ensure_elysium()
                    if eng and eng.STATE.get("book"):
                        return self._json({"rows": eng.STATE["book"].search(term)})
                elif ch == "rh":
                    eng = engines.ensure_rh()
                    if eng and eng.STATE.get("book"):
                        return self._json({"rows": eng.STATE["book"].search(term)})
                elif ch == "solana":
                    with _CACHE_LOCK:
                        cached = (_POOL_CACHE.get("solana") or {}).get("rows") or []
                    if not cached:
                        disk = _jload(DATA / "solana" / "pools_cache.json", None)
                        cached = (disk or {}).get("rows") or []
                        _refresh_pools_bg("solana")
                    return self._json({"rows": engines.solana_search(term, cached, load_chain_config("solana"))})
                elif ch == "bnb":
                    with _CACHE_LOCK:
                        cached = (_POOL_CACHE.get("bnb") or {}).get("rows") or []
                    if not cached:
                        disk = _jload(DATA / "bnb" / "pools_cache.json", None)
                        cached = (disk or {}).get("rows") or []
                        _refresh_pools_bg("bnb")
                    return self._json({"rows": engines.bnb_search(term, cached, load_chain_config("bnb"))})
                elif ch in INK_LIKE:
                    with _CACHE_LOCK:
                        cached = (_POOL_CACHE.get(ch) or {}).get("rows") or []
                    if not cached:
                        cached = (_jload(DATA / ch / "pools_cache.json", None) or {}).get("rows") or []
                        _refresh_pools_bg(ch)
                    return self._json({"rows": INK_LIKE[ch].search(term, cached, load_chain_config(ch))})
                rows = get_pools(ch, False).get("rows") or []
                t_low = term.lower()
                hit = [r for r in rows if not t_low or t_low in f"{r.get('symbol')} {r.get('token')} {r.get('pool')}".lower()]
                return self._json({"rows": hit[:50]})
            if u.path == "/api/portfolio":
                return self._json(get_portfolio(ch, q.get("wallet") or "", q.get("force") == "1"))
            if u.path == "/api/balances":
                ad = ADAPTERS[ch]
                w = q.get("wallet") or ad.wallet_from_env()
                bal = ad.balances(w)
                return self._json({"ok": bool(bal.get("ok")), "wallet": w, "usdc": bal.get("quote"), "hype": bal.get("native"), "whype": 0, **bal})
            if u.path == "/api/tight":
                if ch == "elysium":
                    eng = engines.ensure_elysium()
                    if eng is not None:
                        return self._json(eng._tight_view(q.get("width"), q.get("target")))
                ad = ADAPTERS[ch]
                if not isinstance(ad, EvmAdapter):
                    return self._json({"ok": False, "error": "Tight range hanya untuk EVM (Elysium / RH / BNB / Ink / X Layer)"}, 400)
                cfg = load_chain_config(ch)
                ad._pools_cache = {"t": time.time(), "data": get_pools(ch, False)}
                tv = ad.tight_view(cfg, float(q.get("width") or 2), float(q.get("target") or 5))
                tv.update(auto=STORES[ch].view(), log=STORES[ch].log_tail(12), autoCheckSec=60, practice=practice_mode())
                return self._json(tv)
            if u.path == "/api/auto":
                st = STORES[ch]
                return self._json({**st.view(), "chain": ch, "log": st.log_tail(25), "autoCheckSec": 60,
                                   "practice": practice_mode(), "tpChoices": list(TP_CHOICES)})
            if u.path == "/api/series":
                return self._json(engines.series_for(ch, q.get("pool") or ""))
            if u.path == "/api/depth":
                w = (q.get("wallet") or ADAPTERS[ch].wallet_from_env() or "").strip()
                return self._json(engines.depth_for(ch, w, q.get("id") or "", get_portfolio))
            if u.path == "/api/lptape":
                pid = (q.get("pool") or "").strip()
                hrs = float(q.get("hours") or 6)
                me = (q.get("wallet") or ADAPTERS[ch].wallet_from_env() or "").strip() or None
                pool_row = None
                try:
                    pbook = get_pools(ch)
                    for r in (pbook.get("rows") or []):
                        if str(r.get("pool") or "").lower() == pid.lower():
                            pool_row = r
                            break
                except Exception:
                    pool_row = None
                return self._json(lptape.get_lp_tape(DATA, ch, pid, hours=hrs, pool_row=pool_row, me=me, engines_mod=engines))
            if u.path == "/api/wallets":
                lim = int(q.get("limit") or 30)
                return self._json(lptape.get_smart_wallets(DATA, ch, limit=lim))
            if u.path == "/api/activity":
                return self._json({**feed.recent(q.get("scope") or "all"), "problems": problems.recent()})
            if u.path == "/api/review":
                days = float(q.get("days") or 0) or None
                scope = q.get("scope") or ch
                rows, sources = _closed_positions(scope, refresh=True)
                return self._json({**journal.review(rows, days), "sources": sources})
            if u.path == "/api/wire":
                return self._json(wire_signal.read() if not engines._offline() else {"ok": True, "signal": None})
            if u.path == "/api/pool-alerts":
                return self._json(pool_alerts.view(DATA))
            if u.path == "/api/net":
                rules = limits.load(DATA)
                return self._json({**cashbook.view(DATA, max(0.0, paper_arena.num(q.get("days"), 30.0) or 0.0)), "limits": rules, "today": cashbook.today(DATA)})
            if u.path == "/api/pnl-days":
                rows, sources = _closed_positions("all", refresh=True)
                return self._json({**pnl_calendar.view(DATA, rows, max(0.0, paper_arena.num(q.get("days"), 30.0) or 0.0)),
                                   "reading": [s["chain"] for s in sources if s.get("syncing") and s["kind"] != "chain"]})
            if u.path == "/api/ta-range":
                usd = paper_arena.num(q.get("usd"), 500.0)
                return self._json(ta_view(ch, q.get("pool") or "", q, min(1e7, max(1.0, usd))))
            if u.path == "/api/range-bench":
                return self._json(range_view(ch, q))
            if u.path == "/api/smart-ranges":
                pid = (q.get("pool") or "").strip()
                tape = lptape.get_lp_tape(DATA, ch, pid, hours=6, pool_row=_cached_pool_row(ch, pid)[0], engines_mod=engines)
                return self._json({"ok": bool(tape.get("ok")), "chain": ch, "error": tape.get("error"), **payoff.smart_ranges(tape)})
            if u.path == "/api/paper-arena":
                return self._json(paper_arena.sample_view() if q.get("sample") == "1" else get_arena().view())
            if u.path == "/api/paper-arena/race":
                return self._json(get_arena().detail(q.get("id") or ""))
            if u.path == "/api/edge-lab":
                src = q.get("source") or "real"
                if src not in ("real", "paper") or (q.get("strategy") or "you") not in paper_arena.ORDER:
                    return self._json({"ok": False, "error": "source atau strategi nggak dikenal"}, 400)
                return self._json(edge_lab.sample_view(src) if q.get("sample") == "1"
                                  else edge_lab.view(DATA, src, q.get("strategy") or "you"))
            if u.path == "/api/journal.csv":
                csv_bytes = journal.to_csv(_closed_positions(q.get("scope") or ch)[0]).encode()
                self.send_response(200)
                self.send_header("Content-Type", "text/csv; charset=utf-8")
                self.send_header("Content-Disposition", f'attachment; filename="lp_terminal_journal_{ch}_{datetime.now():%Y%m%d}.csv"')
                self.send_header("Content-Length", str(len(csv_bytes)))
                self.end_headers()
                self.wfile.write(csv_bytes)
                return
            if u.path == "/api/prefs":
                return self._json(_jload(DATA / ch / "ui_prefs.json", {}))
            if u.path == "/api/watchlist":
                return self._json({"rows": get_watchlist(ch)})
            if u.path == "/api/settings":
                return self._json({
                    "chain": ch,
                    "form": settings.form(load_chain_config(ch, True), load_chain_config(ch, False)),
                    "overlay": settings.load_overlay(DATA / ch / "settings.json"),
                })
            if u.path == "/api/swap/tokens":
                ad = ADAPTERS[ch]
                cfg = load_chain_config(ch)
                w = q.get("wallet") or ad.wallet_from_env()
                toks = engines.swap_tokens_for(ch, w)
                if toks is None:
                    toks = ad.swap_tokens(w)
                return self._json({
                    "ok": True, "chain": ch, "swapLabel": ad.meta["swapLabel"],
                    "tokens": toks, "slippagePct": cfg["trade"].get("slippagePct", 1),
                    "via": cfg["trade"].get("swapVia", "auto"),
                    "maxBelowMarketPct": cfg["trade"].get("maxBelowMarketPct", 15), "practice": practice_mode(),
                })
            if u.path == "/api/swap/quote":
                ad = ADAPTERS[ch]
                cfg = load_chain_config(ch)
                w = q.get("wallet") or ad.wallet_from_env()
                pct = float(q.get("pct") or 100)
                slip = float(q.get("slippage") or cfg["trade"].get("slippagePct", 1))
                qres = engines.swap_quote_for(ch, w, q.get("token") or "", pct, slip)
                if qres is None:
                    qres = ad.swap_quote(w, q.get("token") or "", pct, slip)
                return self._json(qres)
            if u.path == "/api/narrative":
                tok = q.get("mint") or q.get("token") or ""
                return self._json({"ok": True, "result": narrative.cached(DATA, ch, tok)})
        except KeyError as exc:
            return self._json({"ok": False, "error": str(exc)}, 400)
        except Exception as exc:
            backlog.error(f"GET {u.path}", ch, exc)
            problems.record(f"{self.command} {u.path}", exc, chain=ch)
            traceback.print_exc()
            return self._json({"ok": False, "error": str(exc)[:300]}, 502)

        name = "index.html" if u.path in ("/", "") else u.path.lstrip("/")
        f = (STATIC / name).resolve()
        if STATIC not in f.parents or not f.is_file():
            return self._send(404, b"not found", "text/plain")
        ctype = {".html": "text/html; charset=utf-8", ".js": "text/javascript; charset=utf-8",
                 ".css": "text/css; charset=utf-8", ".svg": "image/svg+xml", ".png": "image/png", ".json": "application/manifest+json"}.get(f.suffix, "application/octet-stream")
        self._send(200, f.read_bytes(), ctype)

    def do_POST(self):
        if self._refuse_outsider():
            return
        u = urllib.parse.urlparse(self.path)
        q = {k: v[-1] for k, v in urllib.parse.parse_qs(u.query).items()}
        try:
            body = json.loads(self.rfile.read(int(self.headers.get("Content-Length") or 0)) or b"{}")
        except ValueError:
            return self._json({"ok": False, "error": "bad json"}, 400)
        if not isinstance(body, dict):
            return self._json({"ok": False, "error": "Invalid request"}, 400)
        if u.path.startswith("/api/trade/"):
            supplied = [v for v in (q.get("chain"), body.get("chain"), self.headers.get("X-LP-Chain")) if v is not None]
            names = {str(v).strip().lower() for v in supplied}
            if len(names)>1 or names.difference(chains.CHAINS):
                return self._json({"ok": False, "error": "Invalid or conflicting chain"}, 400)
            body = {k:v for k,v in body.items() if not k.startswith("_")}
        ch = _resolve_chain(q, self.headers, body)
        try:
            init_runtime()
            # Everything that can move money, or change a rule that does. The header makes a browser ask first
            # before another website can send this, and the server never says yes to that question.
            if u.path.startswith(("/api/trade/", "/api/auto/", "/api/execution/", "/api/settings", "/api/limits", "/api/pool-alerts")):
                refused = self._refuse_control(body)
                if refused:
                    return self._json({"ok": False, "sent": False, "error": refused}, 403)
                body = {k: v for k, v in body.items() if k != "pin"}
            elif self._foreign_origin():
                return self._json({"ok": False, "error": "forbidden"}, 403)
            if u.path in ("/api/auto/pause-all", "/api/execution/reconcile", "/api/execution/preview"):
                if u.path == "/api/auto/pause-all":
                    return self._json(set_auto_pause(body.get("paused")))
                if u.path == "/api/execution/preview":
                    return self._json(cockpit.preview(body))
                if body.get("chain")!=ch:
                    return self._json({"ok":False,"error":"Chain mismatch"},400)
                return self._json(cockpit.reconcile(DATA, ch, body))
            if u.path == "/api/payoff" or u.path.startswith("/api/paper-arena/"):
                origin = self.headers.get("Origin")
                if origin and urllib.parse.urlsplit(origin).netloc != self.headers.get("Host"):
                    return self._json({"ok": False, "error": "forbidden"}, 403)
                return self._json(payoff_view(ch, body) if u.path == "/api/payoff" else arena_post(ch, u.path, body))
            if u.path.startswith("/api/pro/"):
                origin = self.headers.get("Origin")
                if origin and urllib.parse.urlsplit(origin).netloc != self.headers.get("Host"):
                    return self._json({"ok": False, "error": "forbidden"}, 403)
                return self._json(*dlmm_pro.handle("POST", u.path, body, DATA))
            if u.path.startswith("/api/backlog/"):
                origin = self.headers.get("Origin")
                if origin and urllib.parse.urlsplit(origin).netloc != self.headers.get("Host"):
                    return self._json({"ok": False, "error": "forbidden"}, 403)
                if u.path == "/api/backlog/client":
                    return self._json({"ok": backlog.client(ch, body)})
                if u.path == "/api/backlog/note":
                    return self._json({"ok": True, "id": backlog.note(ch, body.get("text"), body.get("crumbs"))["id"]})
                if u.path == "/api/backlog/clear":
                    backlog.clear()
                    return self._json(backlog.view())
                return self._json({"ok": False, "error": "not found"}, 404)
            if u.path == "/api/activity/clear":
                return self._json({"ok": True, "cleared": feed.clear(), **feed.recent()})
            if u.path == "/api/prefs":
                p = DATA / ch / "ui_prefs.json"
                with _prefs_lock:
                    cur = _jload(p, {})
                    cur.update(body if isinstance(body, dict) else {})
                    _jsave(p, cur)
                return self._json(cur)
            if u.path == "/api/watchlist":
                return self._json({"ok": True, "rows": toggle_watchlist(ch, str(body.get("pool") or ""), str(body.get("symbol") or ""))})
            if u.path == "/api/wallets/scan":
                hrs = float(body.get("hours") or 6)
                max_p = int(body.get("maxPools") or 5)
                me = (ADAPTERS[ch].wallet_from_env() or "").strip() or None
                one_pool = str(body.get("pool") or "").strip()
                pbook = get_pools(ch)
                prows = pbook.get("rows") or []
                if one_pool:
                    match = next((r for r in prows if str(r.get("pool") or "").lower() == one_pool.lower()), None)
                    targets = [match or {"pool": one_pool, "symbol": str(body.get("symbol") or one_pool[:6])}]
                else:
                    targets = prows
                return self._json(lptape.scan_wallet_finder(DATA, ch, targets, hours=hrs, max_pools=max_p, me=me))
            if u.path == "/api/wallets/label":
                return self._json(
                    lptape.label_local_wallet(
                        DATA,
                        ch,
                        str(body.get("wallet") or ""),
                        label=str(body.get("label") or "") if "label" in body else None,
                        starred=bool(body["starred"]) if "starred" in body else None,
                        notes=str(body.get("notes") or ""),
                    )
                )
            if u.path == "/api/decide":
                rec = {**(body if isinstance(body, dict) else {}), "ts": time.time(), "chain": ch}
                dp = DATA / ch / "decisions.jsonl"
                dp.parent.mkdir(parents=True, exist_ok=True)
                with dp.open("a", encoding="utf-8") as fh:
                    fh.write(json.dumps(rec, ensure_ascii=False) + "\n")
                return self._json({"ok": True})
            if u.path == "/api/narrative":
                tok = str(body.get("mint") or body.get("token") or "")
                return self._json(narrative.research(DATA, ch, tok, str(body.get("symbol") or ""), force=bool(body.get("force"))))
            if u.path == "/api/ladder/plan":
                return self._json(engines.ladder_plan(ch, body, load_chain_config(ch)))
            if u.path == "/api/tight/plan":
                real_rev = engines.tight_plan_for(ch, body)
                if real_rev is not None:
                    return self._json(real_rev)
                rev = tight.review_open(
                    tick=int(body.get("tick") or 0), spacing=int(body.get("spacing") or 60),
                    width_pct=float(body.get("widthPct") or 2), usd=float(body.get("usd") or 100),
                    quote_is_token0=False, fee_ppm=3000, slippage_bps=int(body.get("slippageBps") or 100),
                    gross_pct_per_hour=None,
                )
                return self._json(rev)
            if u.path == "/api/settings":
                if body.get("reset"):
                    p = DATA / ch / "settings.json"
                    if p.is_file():
                        p.unlink()
                    with _CACHE_LOCK:
                        _POOL_CACHE.pop(ch, None)
                    return self._json({"ok": True, "overlay": {}, "cfg": load_chain_config(ch, True)})
                changes = body.get("changes") if "changes" in body else body
                ov = settings.save_overlay(DATA / ch / "settings.json", load_chain_config(ch, False), changes or {})
                with _CACHE_LOCK:
                    _POOL_CACHE.pop(ch, None)
                return self._json({"ok": True, "overlay": ov, "cfg": load_chain_config(ch, True)})
            if u.path == "/api/settings/reset":
                p = DATA / ch / "settings.json"
                if p.is_file():
                    p.unlink()
                with _CACHE_LOCK:
                    _POOL_CACHE.pop(ch, None)
                return self._json({"ok": True, "cfg": load_chain_config(ch, True)})
            if u.path == "/api/limits":
                try:
                    return self._json({"ok": True, "limits": limits.save(DATA, body)})
                except ValueError as exc:
                    return self._json({"ok": False, "error": str(exc)}, 400)
            if u.path == "/api/pool-alerts":
                try:
                    return self._json(pool_alerts.configure(DATA, body))
                except ValueError as exc:
                    return self._json({"ok": False, "error": str(exc)}, 400)
            if u.path == "/api/auto/notify-test":
                return self._json({"ok": notify.send("🚨 Tes dari LP Terminal. Kalau ini nyampe, notif darurat stop loss juga nyampe."),
                                   "phone": notify.channels()})
            if u.path == "/api/auto/global":
                g = STORES[ch].set_global(body)
                return self._json({"ok": True, "auto": {**STORES[ch].view(), "global": g}})
            if u.path == "/api/auto/preset":
                gid = str(body["id"])
                name = str(body.get("preset") or "").strip().lower()
                if name not in AUTO_PRESETS:
                    return self._json({"ok": False, "error": f"preset tidak dikenal: {name}"}, 400)
                cur = _live_rule(STORES[ch], gid)
                preset_rule = {k: v for k, v in AUTO_PRESETS[name].items() if k != "label"}
                if name != "clear":                      # a preset sets what trades; an alert only tells, so it stays
                    preset_rule.update({k: cur[k] for k in ("alertUp", "alertDown") if cur.get(k)})
                STORES[ch].set_rule(gid, preset_rule, {"pool": body.get("pool"), "symbol": body.get("symbol")}, time.time())
                return self._json({"ok": True, "preset": name, "auto": STORES[ch].view()})
            if u.path == "/api/auto/rule":
                gid = str(body["id"])
                store = STORES[ch]
                cur = _live_rule(store, gid)
                if body.get("merge"):
                    keys = ("tp", "sl", "trailStart", "trailDrop", "beAt", "alertUp", "alertDown", "above", "below", "flip",
                            "claimMode", "claimMinUsd", "claimMaxTokenUsd", "claimEveryHours", "claimOnAbove")
                    keep = {k: cur.get(k) for k in keys if cur.get(k) is not None}
                    if cur.get("sl") is not None:
                        keep["sl"] = abs(cur["sl"])
                    body = {**keep, **{k: v for k, v in body.items() if k in keys}}
                store.set_rule(gid, body, {"pool": body.get("pool"), "symbol": body.get("symbol")}, time.time())
                return self._json({"ok": True, "auto": store.view()})
            if u.path == "/api/auto/resume":
                gid = str(body["id"])
                if body.get("remove"):
                    STORES[ch].set_rule(gid, {}, None, time.time())
                else:
                    STORES[ch].patch(gid, {"status": "armed", "msg": "dilanjutkan manual", "fails": 0, "outSince": None, "trouble": None, "hit": None})
                return self._json({"ok": True, "auto": STORES[ch].view()})
            if u.path.startswith("/api/trade/"):
                if "expectedPractice" in body and body["expectedPractice"] is not practice_mode():
                    return self._json({"ok":False,"error":"Mode changed. Refresh terminal."},409)
                action = u.path.split("/api/trade/", 1)[1]
                narrow = range_guard.refusal(body, load_chain_config(ch)["position"]) if action == "open" and not practice_mode() else None
                if narrow:
                    return self._json({"ok": False, "sent": False, "retryable": True, "stage": "prepare", "error": narrow})
                if body.get("async") or q.get("async") == "1":
                    return self._json(start_trade_job(ch, action, body))
                return self._json(run_trade_action(ch, action, body))
        except (KeyError, ValueError) as exc:
            if isinstance(exc, KeyError) or u.path.startswith("/api/trade/"):
                backlog.error(f"POST {u.path}", ch, exc)
            return self._json({"ok": False, "error": str(exc)}, 400)
        except Exception as exc:
            backlog.error(f"POST {u.path}", ch, exc)
            problems.record(f"{self.command} {u.path}", exc, chain=ch)
            traceback.print_exc()
            return self._json({"ok": False, "error": str(exc)[:300]}, 502)
        return self._send(404, b"not found", "text/plain")


def _live_rule(store, gid: str) -> dict:
    """The rule a change builds on, or {} when it already finished.

    Solana rules are keyed by pool, so a new position there meets the finished rule of the one before. Its parts
    show as off, so they must not come back, and its PnL peak would trip the new trailing stop at once.
    """
    cur = store.view()["rules"].get(gid) or {}
    if cur.get("status") != "done":
        return cur
    store.patch(gid, {"peakPnlPct": None, "trailStopPct": None})
    return {}


def _chain_pool_loop(chain_id: str) -> None:
    """Keep pools + portfolio cache warm in the background for every chain so switching is instant."""
    time.sleep(6)
    while True:
        try:
            cfg = load_chain_config(chain_id)
            _refresh_pools_bg(chain_id)
            w = ADAPTERS[chain_id].wallet_from_env()
            if w:
                _refresh_pf_bg(chain_id, w)
            wait_s = max(60, int(float(cfg["web"].get("refreshMin", 2)) * 60))
        except Exception as exc:
            backlog.error("refresh otomatis", chain_id, exc)
            problems.record("background refresh", exc, chain=chain_id)
            print(f"[warm:{chain_id}] {exc}", file=sys.stderr, flush=True)
            wait_s = 120
        time.sleep(wait_s)


def _backlog_loop() -> None:
    """Save a running action's steps, and drop yesterday's file at midnight even when nobody is looking."""
    while True:
        time.sleep(15)
        backlog.tick()


def serve(host: str = "0.0.0.0", port: int = 8899) -> None:
    init_runtime()
    def invalidate_solana():
        with _CACHE_LOCK:
            for key in list(_PF_CACHE):
                if key.startswith("solana:"):
                    del _PF_CACHE[key]
    engines.start_background_boot()
    threading.Thread(target=solana_recovery.monitor, args=(DATA, invalidate_solana),
                     daemon=True, name="solana-finality").start()
    threading.Thread(target=_arena_loop, daemon=True, name="paper-arena").start()
    threading.Thread(target=dlmm_pro.loop, args=(lambda: DATA,), daemon=True, name="dlmm-pro-arena").start()
    threading.Thread(target=_cash_loop, daemon=True, name="cashbook").start()
    threading.Thread(target=_backlog_loop, daemon=True, name="backlog").start()
    threading.Thread(target=_path_loop, daemon=True, name="position-paths").start()
    for cid in chains.ALL_CHAINS:
        threading.Thread(target=_chain_auto_loop, args=(cid,), daemon=True, name=f"auto-{cid}").start()
        threading.Thread(target=_chain_pool_loop, args=(cid,), daemon=True, name=f"warm-{cid}").start()
    srv = ThreadingHTTPServer((host, port), Handler)
    mode = "PRACTICE (simulasi)" if practice_mode() else "LIVE"
    print(f"LP Terminal ({VERSION}) · {mode} · http://localhost:{port}", flush=True)
    print("Chains: Elysium (99901) · Robinhood Chain (4663) · Solana DLMM · BNB (56) · Ink (57073) · X Layer (196)", flush=True)
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        srv.server_close()

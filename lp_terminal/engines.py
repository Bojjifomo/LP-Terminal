"""Real on-chain engine bridges for Elysium, Robinhood Chain, and Solana DLMM.

Lazily initializes the full on-chain engines (`elysium_terminal`, `rh_terminal`, and
`lp_terminal.adapters.solana`) so LP Terminal serves 100% real on-chain swap indexes,
sparklines, `jeda maks / swap terakhir`, mini price charts, live NFT portfolios,
visual mcap range bars, Liquidity Depth, LP Tape, Tight Range, KyberSwap -> USDC,
and Jupiter -> USDC — all behind one unified server on port 8899.
"""
from __future__ import annotations

import os
import threading
import time
from pathlib import Path

from .adapters.evm.adapter import EvmAdapter
from .adapters.solana.adapter import SolanaAdapter
from .cli import DATA, load_chain_config

_boot_lock = threading.Lock()
_booted: dict[str, bool] = {}


def _offline() -> bool:
    return os.environ.get("LP_OFFLINE_TEST", "").strip().lower() in ("1", "true", "yes")


def ensure_elysium():
    """Boot the full on-chain Elysium Terminal engine (swap index + pool book + portfolio + depth + lptape)."""
    if _offline():
        return None
    with _boot_lock:
        import elysium_terminal.cli as e_cli
        import elysium_terminal.pools as e_pools
        import elysium_terminal.web as e_web
        if not _booted.get("elysium"):
            e_cli.load_env()
            cfg = load_chain_config("elysium")
            e_web.Handler.cfg = cfg
            ix = e_cli.make_index(cfg)
            e_web.STATE["ix"] = ix
            e_web.STATE["book"] = e_pools.Book(ix, cfg)
            ix.start()
            _booted["elysium"] = True
        return e_web


def ensure_rh():
    """Boot the full on-chain Robinhood Chain engine (swap index + pool book + portfolio)."""
    if _offline():
        return None
    with _boot_lock:
        import rh_terminal.cli as r_cli
        import rh_terminal.pools as r_pools
        import rh_terminal.web as r_web
        if not _booted.get("rh"):
            r_cli.load_env()
            cfg = load_chain_config("rh")
            r_web.Handler.cfg = cfg
            ix = r_cli.make_index(cfg)
            r_web.STATE["ix"] = ix
            r_web.STATE["book"] = r_pools.Book(ix, cfg)
            ix.start()
            _booted["rh"] = True
        return r_web


def normalize_rh_portfolio(pf: dict) -> dict:
    """Ensure RH portfolio rows have the same field shape as Elysium's full app.js (including id/positions/balances)."""
    rows = []
    for r in pf.get("rows") or []:
        row = dict(r)
        if not row.get("id"):
            row["id"] = f"rh-{row.get('pool', '')[:10]}"
        if not row.get("positions"):
            ids = row.get("tokenIds") or row.get("ids") or []
            row["positions"] = [{"tokenId": i} for i in ids] if ids else [{"tokenId": 0}]
        row.setdefault("posCount", len(row["positions"]))
        row.setdefault("ofPool", 1)
        row.setdefault("nth", 1)
        row.setdefault("quoteSymbol", "USDG")
        rows.append(row)
    b = dict(pf.get("balances") or {})
    # Map USDG -> usdc and ETH -> hype keys so the unified header/summary renders RH cleanly
    b.setdefault("usdc", b.get("usdg"))
    b.setdefault("hype", b.get("eth"))
    b.setdefault("whype", b.get("weth") or 0)
    return {**pf, "rows": rows, "balances": b}


def start_background_boot() -> None:
    """Warm up Elysium & RH on-chain swap indexes in background threads so server startup is instant."""
    if _offline():
        return
    for fn, name in ((ensure_elysium, "elysium"), (ensure_rh, "rh")):
        def _run(f=fn, n=name):
            try:
                f()
            except Exception as exc:
                print(f"[engine:{n}] init deferred: {exc}", flush=True)
        threading.Thread(target=_run, daemon=True).start()

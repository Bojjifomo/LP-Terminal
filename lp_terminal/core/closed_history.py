"""Where 📊 Review gets its closed positions, per chain.

  ink, xlayer, elysium, rh   every trade of the wallet, read from the chain (core/evm_history.py)
  solana             every closed position, read from Meteora
  bnb                the net journal (core/cashbook.py), which knows re-entries and closes made elsewhere, and the older
                     journal rows for what was closed before it existed. Also the others until their first read is done.
The reads run in the background; Review always answers at once from what is on disk. Never signs.
"""
from __future__ import annotations

import json
import threading
import time
from pathlib import Path

from . import cashbook, evm_history, execution, journal

EVM = tuple(evm_history.CHAINS)
FROM_CHAIN = (*EVM, "solana")
AGAIN_SEC, SAME_CLOSE_SEC = 45, 120
_lock = threading.Lock()
_state: dict[tuple, dict] = {}                           # (folder, chain, wallet) -> {"running", "at", "error"}


def _file(data, chain: str, wallet: str) -> Path:
    return Path(data) / chain / f"history-{wallet[:12].lower() if chain in EVM else wallet[:12]}.json"


def _load(path: Path) -> dict:
    try:
        got = json.loads(path.read_text())
        return got if isinstance(got, dict) else {}
    except (OSError, ValueError):
        return {}


def _save(path: Path, book: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    execution.write(path, book)


# ------------------------------------------------------------------ solana ----
def _num(v) -> float:
    return cashbook._num(v) or 0.0


def solana_rows(pool: dict, positions: list[dict]) -> list[dict]:
    """Slices of one ladder close together: they are one trade."""
    out: list[dict] = []
    names = [str(pool.get(k) or "?") for k in ("tokenX", "tokenY")]
    symbol = names[0] if names[1] in ("SOL", "USDC", "USDT") else names[1] if names[0] in ("SOL", "USDC", "USDT") else "/".join(names)
    for p in sorted((p for p in positions if p.get("closedAt")), key=lambda p: p["closedAt"]):
        dep = _num(((p.get("allTimeDeposits") or {}).get("total") or {}).get("usd"))
        if dep <= 0 or cashbook._num(p.get("pnlUsd")) is None:
            continue
        if not out or p["closedAt"] - out[-1]["ts"] > SAME_CLOSE_SEC:
            out.append({"ts": p["closedAt"], "chain": "solana", "symbol": symbol, "pool": pool["poolAddress"], "how": "close", "depositUsd": 0.0, "pnlUsd": 0.0,
                        "opened": p.get("createdAt") or p["closedAt"]})
        r = out[-1]
        r["ts"], r["opened"] = p["closedAt"], min(r["opened"], p.get("createdAt") or p["closedAt"])
        r["depositUsd"] += dep
        r["pnlUsd"] += _num(p["pnlUsd"])
    for r in out:
        r["heldHours"] = round((r["ts"] - r.pop("opened")) / 3600, 2)
        r["pnlPct"] = round(r["pnlUsd"] / r["depositUsd"] * 100, 3)
        r["pnlUsd"], r["depositUsd"] = round(r["pnlUsd"], 4), round(r["depositUsd"], 2)
    return out


def _sync_solana(wallet: str, book: dict, save) -> None:
    from ..adapters.solana import api
    book.setdefault("pools", {})
    for i, pool in enumerate(api.portfolio(wallet)):
        key, closed = pool["poolAddress"], pool.get("lastClosedAt") or 0
        if not closed or (book["pools"].get(key) or {}).get("closedAt") == closed:
            continue
        book["pools"][key] = {"closedAt": closed, "rows": solana_rows(pool, api.position_pnl(key, wallet, "closed"))}
        if i % 10 == 9:
            save(book)
    book["at"] = time.time()
    save(book)


def _sync(data, chain: str, wallet: str) -> None:
    path = _file(data, chain, wallet)
    book = _load(path)
    if chain in EVM:
        evm_history.sync(chain, wallet, book, lambda b: _save(path, b))
    else:
        _sync_solana(wallet, book, lambda b: _save(path, b))


def refresh(data, chain: str, wallet: str, wait: bool = False) -> None:
    """Start reading what is new, unless that is running or was just done."""
    if chain not in FROM_CHAIN or not wallet:
        return
    key = (str(data), chain, wallet.lower())
    with _lock:
        s = _state.setdefault(key, {"running": False, "at": 0.0, "error": None})
        if s["running"] or time.time() - s["at"] < AGAIN_SEC:
            return
        s["running"] = True

    def work():
        error = None
        try:
            _sync(data, chain, wallet)
        except Exception as exc:
            error = str(exc)[:160] or type(exc).__name__
        with _lock:
            s.update(running=False, at=time.time(), error=error)
    if wait:
        return work()
    threading.Thread(target=work, daemon=True, name=f"history-{chain}").start()


# ------------------------------------------------------------------ rows for Review ----
def _booked(data, chain: str) -> list[dict]:
    """Net journal first; a journal row it does not explain is kept as it was."""
    rows, times = [], []
    for j in cashbook.journeys(data):
        if j["chain"] != chain or not j["closedAt"]:
            continue
        if j["waiting"] or j.get("noBasis") or not j["inUsd"]:
            continue                                     # its amounts are not known (yet): the old row stands in
        times.append((j["closedAt"], str(j.get("pool") or "").lower()))
        rows.append({"ts": j["closedAt"], "chain": chain, "symbol": j["symbol"], "pool": j["pool"], "how": "close", "auto": j["auto"], "depositUsd": round(j["inUsd"], 2),
                     "pnlUsd": j["netUsd"], "pnlPct": round(j["netUsd"] / j["inUsd"] * 100, 3), "heldHours": round((j["closedAt"] - j["openedAt"]) / 3600, 2)})
    for r in journal.load(data, chain):
        ts, pool = r.get("ts") or 0, str(r.get("pool") or "").lower()
        if not any(abs(ts - t) <= SAME_CLOSE_SEC and (not pool or not p or p == pool) for t, p in times):
            rows.append(r)
    return rows


def _even(r: dict) -> bool:
    """Opened and closed again without a move: neither a win nor a loss."""
    pnl, dep = cashbook._num(r.get("pnlUsd")), cashbook._num(r.get("depositUsd"))
    return pnl is not None and bool(dep) and abs(pnl) < max(0.05, dep * 0.0005)


def rows(data, wallets: dict[str, str]) -> tuple[list[dict], list[dict]]:
    """(closed positions, where they came from) for the given chains: {chain: wallet}."""
    out, sources = [], []
    for chain, wallet in wallets.items():
        got, src = None, {"chain": chain, "kind": "journal"}
        if chain in FROM_CHAIN and wallet:
            book, s = _load(_file(data, chain, wallet)), _state.get((str(data), chain, wallet.lower())) or {}
            src.update(syncing=bool(s.get("running")), error=s.get("error"), at=book.get("at"))
            if book.get("at"):                           # a first read that is not finished would show half the trades as all
                if chain in EVM:
                    got = evm_history.closed_rows(chain, book)
                    src["skipped"] = book.get("skipped") or 0
                else:
                    got = [r for p in book["pools"].values() for r in p["rows"]]
                src["kind"] = "chain"
        if got is None:
            got = _booked(data, chain)
            src["booksSince"] = min((o["ts"] for o in cashbook.ops(data) if o["chain"] == chain), default=None)
        src["since"] = min((r["ts"] for r in got if r.get("ts")), default=None)
        out += [{**{k: v for k, v in r.items() if k != "pricePath"}, "even": _even(r)} for r in got]
        sources.append(src)
    return sorted(out, key=lambda r: r.get("ts") or 0), sources

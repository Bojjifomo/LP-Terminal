"""The profit curve and the calendar of 📒 Catatan: every closed position with the local day it was closed on.

Two sources that never overlap, per chain:
  the net journal (core/cashbook.py)    from its first trade on; after gas and swaps
  the history Review shows              only what was closed before that; marked "old", because gas and the sale of the token
                                        can be missing there
Reads files only, never a chain.
"""
from __future__ import annotations

import time
from collections import defaultdict

from . import cashbook


def _day(ts: float) -> str:
    return time.strftime("%Y-%m-%d", time.localtime(ts))


def trades(data, history: list[dict]) -> list[dict]:
    """Oldest first."""
    starts: dict[str, float] = {}
    for o in cashbook.ops(data):
        starts[o["chain"]] = min(o["ts"], starts.get(o["chain"], o["ts"]))
    out = [{"t": j["closedAt"], "chain": j["chain"], "symbol": j["symbol"] or "?", "netUsd": j["netUsd"], "old": False, "exact": j["exact"]}
           for j in cashbook.journeys(data) if j["closedAt"] and not j["waiting"] and not j.get("noBasis")]
    for r in history:
        ts, usd = cashbook._num(r.get("ts")), cashbook._num(r.get("pnlUsd"))
        if ts and usd is not None and ts < starts.get(r.get("chain"), float("inf")):
            out.append({"t": ts, "chain": r.get("chain"), "symbol": r.get("symbol") or "?", "netUsd": usd, "old": True, "exact": False})
    out.sort(key=lambda t: t["t"])
    return [{**t, "day": _day(t["t"])} for t in out]


def _best(rows: list[dict]) -> dict | None:
    """The coin that earned the most, and what is left without it."""
    coins: dict[tuple, float] = defaultdict(float)
    for t in rows:
        coins[(t["chain"], t["symbol"])] += t["netUsd"]
    if len(coins) < 2:
        return None
    (chain, symbol), usd = max(coins.items(), key=lambda kv: kv[1])
    if usd <= 0:
        return None
    return {"chain": chain, "symbol": symbol, "netUsd": round(usd, 2), "restUsd": round(sum(coins.values()) - usd, 2), "coins": len(coins)}


def view(data, history: list[dict], days: float = 30, now: float | None = None) -> dict:
    now = now or time.time()
    every = trades(data, history)
    cut = now - days * 86400 if days else 0
    span = [t for t in every if t["t"] >= cut]
    total = lambda rows: round(sum(t["netUsd"] for t in rows), 2)  # noqa: E731
    return {"ok": True, "days": days, "now": now, "today": _day(now), "from": cut or (every[0]["t"] if every else now), "trades": every,
            "range": {"n": len(span), "netUsd": total(span), "bookUsd": total([t for t in span if not t["old"]]),
                      "oldUsd": total([t for t in span if t["old"]]), "oldN": sum(t["old"] for t in span), "best": _best(span)}}

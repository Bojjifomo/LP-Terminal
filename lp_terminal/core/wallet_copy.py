"""How another LP opened its last positions, read from the wallet finders' databases (read-only).

last_opens() gives the latest openings of one wallet, newest first, each with its range in percent of the
price at that moment. The Paper Arena races that range. Nothing here can trade.
"""
from __future__ import annotations

import math
from pathlib import Path

from . import chains, lptape

QUOTES = {"USDC", "USDT", "USDG", "USDT0", "USD1", "WETH", "ETH", "WHYPE", "HYPE", "WBNB", "BNB", "SOL", "WSOL"}
ZERO = "0x" + "0" * 40


def _range(lo: float, hi: float, slices: int) -> dict | None:
    lo, hi = max(-98.0, round(lo, 2)), min(900.0, round(hi, 2))
    return {"kind": "range", "lo": lo, "hi": hi, "slices": max(1, min(12, int(slices or 1)))} if hi - lo >= 0.05 else None


def _evm(conn, chain: str, wallet: str, limit: int) -> list[dict]:
    cols = {r[1] for r in conn.execute("PRAGMA table_info(events)")}
    key = "pos_key" if "pos_key" in cols else "token_id"
    rows = conn.execute(f"""
        SELECT e.block, e.ts, LOWER(e.pool) AS pool, e.tl, e.tu, e.a0, e.a1, e.u0, e.u1, p.dep_usd, p.pnl_usd,
               LOWER(l.c0) AS c0, LOWER(l.c1) AS c1, t0.symbol AS s0, t1.symbol AS s1, t0.decimals AS d0, t1.decimals AS d1
        FROM positions p JOIN events e ON e.rowid = (SELECT x.rowid FROM events x WHERE x.{key} = p.{key} ORDER BY x.block, x.log_index LIMIT 1)
        JOIN pools l ON LOWER(l.id) = LOWER(e.pool)
        LEFT JOIN tokens t0 ON LOWER(t0.addr) = LOWER(l.c0) LEFT JOIN tokens t1 ON LOWER(t1.addr) = LOWER(l.c1)
        WHERE LOWER(p.owner) = ? AND p.launch = 0 AND e.tl < e.tu AND e.u0 > 0 AND e.u1 > 0
        ORDER BY e.ts DESC LIMIT ?""", (wallet.lower(), limit * 12)).fetchall()
    groups: dict[tuple, list] = {}
    for r in rows:
        groups.setdefault((r["pool"], r["block"]), []).append(r)
    known = {str(v).lower() for k, v in chains.CHAINS[chain]["contracts"].items() if k in ("usdc", "usdt0", "usdg", "wrappedNative")} | {ZERO}
    out = []
    for (pool, _), legs in groups.items():
        r = legs[0]
        q0, q1 = ((r[c] in known) or str(r[s] or "").upper() in QUOTES for c, s in (("c0", "s0"), ("c1", "s1")))
        if q0 == q1 or r["d0"] is None or r["d1"] is None:
            continue                                         # two quotes, or none: nobody can say which way is down
        tick = math.log(r["u0"] / r["u1"] * 10 ** (r["d1"] - r["d0"])) / math.log(1.0001)
        lo, hi, full = lptape._tick_range_pct(min(x["tl"] for x in legs), max(x["tu"] for x in legs), tick, q0)
        setup = None if full or lo is None else _range(lo, hi, len(legs))
        if setup:
            usd = sum((x["a0"] or 0) * x["u0"] + (x["a1"] or 0) * x["u1"] for x in legs)
            out.append({"pool": pool, "symbol": r["s1"] if q0 else r["s0"], "ts": r["ts"], "usd": round(usd, 2), "setup": setup, "approx": False})
    return out


def _solana(conn, wallet: str, limit: int) -> list[dict]:
    out = []
    for r in conn.execute("""SELECT p.pool, p.pmin, p.pmax, p.entry_px, p.slices, p.open_ts, p.dep_usd, l.name FROM positions p
            LEFT JOIN pools l ON l.id = p.pool WHERE p.owner = ? AND p.entry_px > 0 AND p.pmin > 0 ORDER BY p.open_ts DESC LIMIT ?""", (wallet, limit * 3)):
        setup = _range((r["pmin"] / r["entry_px"] - 1) * 100, (r["pmax"] / r["entry_px"] - 1) * 100, r["slices"])
        if setup:
            out.append({"pool": r["pool"], "symbol": r["name"], "ts": r["open_ts"], "usd": r["dep_usd"], "setup": setup, "approx": False})
    return out


def _own(conn, wallet: str, limit: int) -> list[dict]:
    """The terminal's own scan. Its percents are from the price at the scan, not at the opening."""
    out = []
    for r in conn.execute("SELECT pool, symbol, usd, lo_pct, hi_pct, ts FROM lp_events WHERE wallet = ? AND kind = 'add' AND lo_pct IS NOT NULL ORDER BY ts DESC LIMIT ?",
                          (wallet, limit * 3)):
        setup = _range(r["lo_pct"], r["hi_pct"], 1)
        if setup:
            out.append({"pool": r["pool"], "symbol": r["symbol"], "ts": r["ts"], "usd": r["usd"], "setup": setup, "approx": True})
    return out


def last_opens(data_dir: Path, chain: str, wallet: str, limit: int = 10) -> list[dict]:
    wallet, out = str(wallet or "").strip(), []
    db, own = lptape.discover_wallet_finder_db(chain), lptape._local_wf_path(data_dir, chain)
    for path, read in ((db, lambda c: _solana(c, wallet, limit) if chain == "solana" else _evm(c, chain, wallet, limit)),
                       (own, lambda c: _own(c, lptape._norm_wallet(chain, wallet), limit))):
        if out or not path or not path.is_file():
            continue
        conn = lptape._ro_connect(path)
        try:
            out = read(conn)
        finally:
            conn.close()
    return sorted(out, key=lambda o: -(o["ts"] or 0))[:limit]

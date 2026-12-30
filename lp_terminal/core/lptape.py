"""Unified 4-Chain LP Tape & Smart Wallet Finder Engine (stdlib only, 0 new API keys).

Routing design:
- Elysium & Robinhood Chain:
    Strictly READ-ONLY routing (`?mode=ro`) to the existing `elysium-wallet-finder`
    and `rh-wallet-finder` SQLite databases (`data/wallets.db`), combined with live
    RPC fallback for fresh pool events and Smart LP wallet tagging on every tape row.
- Solana (Meteora DLMM) & BNB Chain (PancakeSwap V3 / Uniswap V3 & V4):
    Built-in on-chain LP Tape scanner + local SQLite Smart Wallet Finder index
    (`data/<chain>/wallet_finder.db`) that automatically records every LP move,
    scores active LP wallets, and supports 1-click multi-pool scanning & labeling.
"""
from __future__ import annotations

import json
import math
import os
import sqlite3
import ssl
import threading
import time
import urllib.error
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Any

from . import chains
from ..adapters.evm.keccak import topic

# EVM LP event topics
T_MODIFY = topic("ModifyLiquidity(bytes32,address,int24,int24,int256,bytes32)")
T_MINT = topic("Mint(address,address,int24,int24,uint128,uint256,uint256)")
T_BURN = topic("Burn(address,int24,int24,uint128,uint256,uint256)")

METEORA_DLMM_PROGRAM = "LBUZKhRxPF3XUpBCjp4YzTKgLccjZhTSDM9YuVaPwxo"
SOL_MINT = "So11111111111111111111111111111111111111112"

_TAPE_CACHE: dict[tuple[str, str, float], dict] = {}
_TAPE_LOCK = threading.Lock()
_CACHE_TTL = 45.0
_MAX_TX_LOOKUPS = 30


# ── Helpers ───────────────────────────────────────────────────────────────────


def _offline() -> bool:
    return os.environ.get("LP_OFFLINE", "").lower() in ("1", "true", "yes")


def _ssl_ctx() -> ssl.SSLContext:
    ctx = ssl.create_default_context()
    return ctx


def _rpc_post(url: str, payload: Any, timeout: float = 12.0) -> Any:
    raw = json.dumps(payload).encode("utf-8")
    req = urllib.request.Request(
        url,
        data=raw,
        headers={"Content-Type": "application/json", "User-Agent": "lp-terminal/lptape"},
        method="POST",
    )
    with urllib.request.urlopen(req, timeout=timeout, context=_ssl_ctx()) as resp:
        return json.loads(resp.read().decode("utf-8"))


def _evm_words(hexdata: str) -> list[str]:
    h = (hexdata or "0x")[2:]
    return [h[i : i + 64] for i in range(0, len(h) - (len(h) % 64), 64)]


def _evm_int(word: str, bits: int = 256, signed: bool = False) -> int:
    v = int(word[-((bits + 3) // 4) :], 16)
    if signed and v >= (1 << (bits - 1)):
        v -= 1 << bits
    return v


def _v3_amounts(liq: float, lo: int, hi: int, tick: int) -> tuple[float, float]:
    sa = 1.0001 ** (lo / 2.0)
    sb = 1.0001 ** (hi / 2.0)
    sp = 1.0001 ** (tick / 2.0)
    if tick < lo:
        return liq * (1.0 / sa - 1.0 / sb), 0.0
    if tick >= hi:
        return 0.0, liq * (sb - sa)
    return liq * (1.0 / sp - 1.0 / sb), liq * (sp - sa)


def _tick_range_pct(lo: int, hi: int, tick: int | None, quote_is_0: bool) -> tuple[float | None, float | None, bool]:
    full = (hi - lo) > 1_500_000
    if tick is None or full:
        return None, None, full
    try:
        def _pct(t: int) -> float:
            d = max(-200_000, min(200_000, t - tick))
            r = 1.0001 ** d
            return ((1.0 / r) - 1.0) * 100.0 if quote_is_0 else (r - 1.0) * 100.0

        a, b = sorted((_pct(lo), _pct(hi)))
        return round(a, 2), round(b, 2), False
    except (OverflowError, ZeroDivisionError):
        return None, None, full


def _grade(score: float | None) -> str:
    if score is None:
        return "–"
    if score >= 80:
        return "S"
    if score >= 65:
        return "A"
    if score >= 50:
        return "B"
    if score >= 35:
        return "C"
    return "D"


# ── External Wallet Finder DB Routing (RH & Elysium, strictly read-only) ─────


def discover_wallet_finder_db(chain_id: str) -> Path | None:
    """Locate existing rh-wallet-finder or elysium-wallet-finder `wallets.db`."""
    cid = str(chain_id or "").lower()
    if cid == "rh":
        env_key = "RH_WALLET_DB"
        repo_names = ("rh-wallet-finder", "rh_wallet_finder")
    elif cid == "elysium":
        env_key = "ELYSIUM_WALLET_DB"
        repo_names = ("elysium-wallet-finder", "elysium_wallet_finder")
    elif cid == "ink":
        env_key = "INKWF_DB"
        repo_names = ("ink-wallet-finder", "ink_wallet_finder")
    elif cid == "solana":
        env_key = "SOLWF_DB"
        repo_names = ("solana-wallet-finder", "solana_wallet_finder")
    else:
        return None

    raw_env = (os.environ.get(env_key) or "").strip()
    if raw_env:
        p = Path(raw_env).expanduser()
        if p.is_file():
            return p
        for sub in (p / "wallets.db", p / "data" / "wallets.db"):
            if sub.is_file():
                return sub

    here = Path(__file__).resolve()
    roots = [
        here.parents[3],  # sibling repo directory (e.g. /home/antigravity/Bojjifomo or ~/Projects/src)
        Path.home() / "Projects" / "src",
        Path.home() / "Projects",
        Path.home(),
        Path.home() / "Desktop",
    ]
    matches: list[Path] = []
    seen: set[str] = set()
    for root in roots:
        if not root.is_dir():
            continue
        for rname in repo_names:
            for cand in (root / rname / "data" / "wallets.db", root / rname / "wallets.db"):
                if cand.is_file():
                    k = str(cand.resolve())
                    if k not in seen:
                        seen.add(k)
                        matches.append(cand)
    if not matches:
        return None
    matches.sort(key=lambda p: p.stat().st_mtime, reverse=True)
    return matches[0]


def _ro_connect(db_path: Path) -> sqlite3.Connection:
    conn = sqlite3.connect(f"file:{db_path}?mode=ro", uri=True, timeout=3.0)
    conn.row_factory = sqlite3.Row
    return conn


def _lookup_external_smart_wallets(db_path: Path | None, addrs: list[str]) -> dict[str, dict]:
    if not db_path or not db_path.is_file() or not addrs:
        return {}
    clean = list(dict.fromkeys(a.lower() for a in addrs if a))
    if not clean:
        return {}
    out: dict[str, dict] = {}
    conn = None
    try:
        conn = _ro_connect(db_path)
        ph = ",".join("?" * len(clean))
        rows = conn.execute(
            f"""
            SELECT LOWER(w.addr) AS addr, w.score, w.n_pos, w.n_open, w.n_closed, w.last_seen,
                   l.label, l.starred, l.ref
            FROM wallets w
            LEFT JOIN labels l ON LOWER(l.addr) = LOWER(w.addr)
            WHERE LOWER(w.addr) IN ({ph})
            """,
            clean,
        ).fetchall()
        for r in rows:
            sc = float(r["score"]) if r["score"] is not None else None
            out[r["addr"]] = {
                "score": round(sc, 1) if sc is not None else None,
                "grade": _grade(sc),
                "nPos": int(r["n_pos"] or 0),
                "nOpen": int(r["n_open"] or 0),
                "label": r["label"] or "",
                "starred": bool(r["starred"]),
                "ref": r["ref"] or "",
            }
        # Enrich with realized PnL / win-rate from positions
        p_rows = conn.execute(
            f"""
            SELECT LOWER(owner) AS addr,
                   COUNT(*) AS n_val,
                   SUM(CASE WHEN pnl_usd > 0 THEN 1 ELSE 0 END) AS wins,
                   COALESCE(SUM(pnl_usd), 0) AS pnl_usd,
                   COALESCE(SUM(fee_usd), 0) AS fee_usd
            FROM positions
            WHERE LOWER(owner) IN ({ph}) AND valued = 1 AND launch = 0
            GROUP BY LOWER(owner)
            """,
            clean,
        ).fetchall()
        for pr in p_rows:
            entry = out.setdefault(pr["addr"], {"score": None, "grade": "–", "label": "", "starred": False})
            nv = int(pr["n_val"] or 0)
            entry["pnlUsd"] = round(float(pr["pnl_usd"] or 0.0), 2)
            entry["feeUsd"] = round(float(pr["fee_usd"] or 0.0), 2)
            entry["winRate"] = round((int(pr["wins"] or 0) / nv) * 100.0, 1) if nv > 0 else None
        # Also include labels for wallets not yet scored
        l_rows = conn.execute(
            f"SELECT LOWER(addr) AS addr, label, starred, ref FROM labels WHERE LOWER(addr) IN ({ph})",
            clean,
        ).fetchall()
        for lr in l_rows:
            entry = out.setdefault(lr["addr"], {"score": None, "grade": "–"})
            if lr["label"]:
                entry["label"] = lr["label"]
            if lr["starred"]:
                entry["starred"] = True
            if lr["ref"]:
                entry["ref"] = lr["ref"]
    except Exception:
        pass
    finally:
        if conn is not None:
            conn.close()
    return out


def _read_external_tape(
    db_path: Path,
    chain_id: str,
    pool_id: str,
    hours: float,
    pool_row: dict | None,
    me: str | None,
    limit: int = 40,
) -> dict | None:
    """Read pool LP events directly from rh-wallet-finder or elysium-wallet-finder wallets.db."""
    if not db_path.is_file():
        return None
    pid = str(pool_id or "").lower()
    now = time.time()
    since_ts = int(now - hours * 3600)
    conn = None
    try:
        conn = _ro_connect(db_path)
        cols_e = {r[1] for r in conn.execute("PRAGMA table_info(events)").fetchall()}
        has_pos_key = "pos_key" in cols_e
        if has_pos_key:
            join_cond = "p.pos_key = e.pos_key"
        else:
            join_cond = "p.token_id = e.token_id"

        # Check database freshness
        mx_row = conn.execute("SELECT MAX(ts) AS mx FROM events").fetchone()
        db_max_ts = int(mx_row["mx"] or 0) if mx_row else 0
        db_age_min = max(0, int((now - db_max_ts) / 60)) if db_max_ts else None

        ev_rows = conn.execute(
            f"""
            SELECT e.block, e.log_index, e.tx, e.ts, e.tl, e.tu, e.delta,
                   e.v_state, e.a0, e.a1, e.u0, e.u1, p.owner
            FROM events e
            LEFT JOIN positions p ON {join_cond}
            WHERE LOWER(e.pool) = ? AND e.ts >= ?
            ORDER BY e.block DESC, e.log_index DESC
            LIMIT ?
            """,
            (pid, since_ts, limit),
        ).fetchall()

        tick = pool_row.get("tick") if isinstance(pool_row, dict) else None
        key = (pool_row.get("key") or {}) if isinstance(pool_row, dict) else {}
        quote = str((pool_row or {}).get("quote") or "").lower()
        q_is_0 = bool(quote and str(key.get("currency0") or "").lower() == quote)
        qusd = (pool_row or {}).get("quoteUsd")
        tusd = (pool_row or {}).get("priceUsd")
        dt = int((pool_row or {}).get("decimals") or 18)
        dq = 6 if chain_id == "rh" and (pool_row or {}).get("quoteSymbol") == "USDG" else (
            6 if (pool_row or {}).get("quoteSymbol") == "USDC" else 18
        )

        # Fallback: determine quote_is_0 from pools table in DB
        if not key:
            prow = conn.execute("SELECT c0, c1 FROM pools WHERE LOWER(id) = ?", (pid,)).fetchone()
            if prow and quote:
                q_is_0 = str(prow["c0"] or "").lower() == quote

        wallets_seen = [str(r["owner"]).lower() for r in ev_rows if r["owner"]]
        smart_map = _lookup_external_smart_wallets(db_path, wallets_seen)

        rows = []
        for r in ev_rows:
            delta_s = str(r["delta"] or "0")
            try:
                delta_i = int(delta_s)
            except ValueError:
                continue
            if delta_i == 0:
                continue
            kind = "add" if delta_i > 0 else "remove"
            lo = int(r["tl"]) if r["tl"] is not None else 0
            hi = int(r["tu"]) if r["tu"] is not None else 0
            usd = None
            approx = False
            if int(r["v_state"] or 0) > 0 and (r["a0"] is not None or r["a1"] is not None):
                a0 = float(r["a0"] or 0.0)
                a1 = float(r["a1"] or 0.0)
                u0 = float(r["u0"] or 0.0)
                u1 = float(r["u1"] or 0.0)
                val = a0 * u0 + a1 * u1
                if val > 0:
                    usd = round(val, 2)
            if usd is None and tick is not None and qusd and tusd:
                a0_raw, a1_raw = _v3_amounts(abs(delta_i), lo, hi, int(tick))
                aq, at = (a0_raw, a1_raw) if q_is_0 else (a1_raw, a0_raw)
                val = aq / (10 ** dq) * float(qusd) + at / (10 ** dt) * float(tusd)
                if val > 0:
                    usd = round(val, 2)
                    approx = True
            lo_pct, hi_pct, full = _tick_range_pct(lo, hi, int(tick) if tick is not None else None, q_is_0)
            who = str(r["owner"]).lower() if r["owner"] else None
            sm = smart_map.get(who) if who else None
            rows.append({
                "kind": kind,
                "wallet": who,
                "me": bool(me and who and who == me.lower()),
                "usd": usd,
                "approx": approx,
                "loPct": lo_pct,
                "hiPct": hi_pct,
                "full": full,
                "tx": r["tx"],
                "block": int(r["block"] or 0),
                "at": int(r["ts"] or 0) or None,
                "smart": sm,
            })

        adds = [x["usd"] for x in rows if x["kind"] == "add" and x["usd"]]
        rems = [x["usd"] for x in rows if x["kind"] == "remove" and x["usd"]]
        smart_cnt = len({x["wallet"] for x in rows if x.get("wallet") and x.get("smart") and (x["smart"].get("score") or 0) >= 50})
        repo_lbl = "rh-wallet-finder" if chain_id == "rh" else "elysium-wallet-finder"
        return {
            "ok": True,
            "chain": chain_id,
            "pool": pool_id,
            "hours": hours,
            "t": now,
            "source": f"{repo_lbl} (wallets.db)",
            "dbAgeMin": db_age_min,
            "rows": rows,
            "addUsd": round(sum(adds), 2),
            "removeUsd": round(sum(rems), 2),
            "wallets": len({x["wallet"] for x in rows if x["wallet"]}),
            "smartCount": smart_cnt,
            "note": f"Routed dari {repo_lbl}/wallets.db (read-only{f', update {db_age_min}m lalu' if db_age_min is not None else ''}).",
        }
    except Exception:
        return None
    finally:
        if conn is not None:
            conn.close()


# ── Local Built-in Wallet Finder DB (Solana & BNB) ───────────────────────────


def _local_wf_path(data_dir: Path, chain_id: str) -> Path:
    return Path(data_dir) / chain_id / "wallet_finder.db"


def _init_local_wf(path: Path) -> sqlite3.Connection:
    path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(str(path), timeout=5.0)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA journal_mode=WAL")
    conn.executescript(
        """
        CREATE TABLE IF NOT EXISTS lp_events (
            tx TEXT NOT NULL,
            pool TEXT NOT NULL,
            wallet TEXT NOT NULL,
            kind TEXT NOT NULL,
            usd REAL,
            lo_pct REAL,
            hi_pct REAL,
            ts INTEGER NOT NULL,
            symbol TEXT,
            PRIMARY KEY (tx, pool, wallet, kind)
        );
        CREATE INDEX IF NOT EXISTS lpe_wallet ON lp_events(wallet);
        CREATE INDEX IF NOT EXISTS lpe_pool_ts ON lp_events(pool, ts);
        CREATE TABLE IF NOT EXISTS wallets (
            wallet TEXT PRIMARY KEY,
            first_seen INTEGER,
            last_seen INTEGER,
            events_count INTEGER DEFAULT 0,
            add_count INTEGER DEFAULT 0,
            remove_count INTEGER DEFAULT 0,
            pools_count INTEGER DEFAULT 0,
            add_usd REAL DEFAULT 0,
            remove_usd REAL DEFAULT 0,
            avg_size_usd REAL DEFAULT 0,
            avg_width_pct REAL,
            top_pools TEXT DEFAULT '[]',
            score REAL DEFAULT 0,
            updated_at INTEGER
        );
        CREATE TABLE IF NOT EXISTS labels (
            wallet TEXT PRIMARY KEY,
            label TEXT DEFAULT '',
            notes TEXT DEFAULT '',
            starred INTEGER DEFAULT 0,
            updated_at INTEGER
        );
        """
    )
    return conn


def _norm_wallet(chain_id: str, addr: str) -> str:
    s = str(addr or "").strip()
    return s if chain_id == "solana" else s.lower()


def _compute_local_score(
    add_usd: float,
    remove_usd: float,
    events_count: int,
    pools_count: int,
    last_seen: int,
    now: float,
) -> float:
    """Score an LP wallet (0–100) from on-chain capital deployed, round-trips, pool breadth, and recency."""
    vol = max(0.0, add_usd + remove_usd)
    size_pts = min(40.0, math.log10(max(1.0, vol)) * 8.0) if vol > 0 else 0.0
    activity_pts = min(20.0, events_count * 2.5)
    breadth_pts = min(20.0, pools_count * 5.0)
    roundtrip_pts = 10.0 if (add_usd > 0 and remove_usd > 0) else (4.0 if add_usd > 0 else 0.0)
    age_days = max(0.0, (now - last_seen) / 86400.0) if last_seen else 30.0
    recency_pts = max(0.0, 10.0 - age_days * 1.2)
    return round(min(100.0, size_pts + activity_pts + breadth_pts + roundtrip_pts + recency_pts), 1)


def record_local_events(data_dir: Path, chain_id: str, pool: str, symbol: str, rows: list[dict]) -> int:
    """Persist discovered Solana/BNB LP tape rows into local wallet_finder.db and recompute wallet scores."""
    if chain_id not in ("solana", "bnb", "ink", "xlayer") or not rows:
        return 0
    path = _local_wf_path(data_dir, chain_id)
    now = int(time.time())
    touched: set[str] = set()
    conn = _init_local_wf(path)
    try:
        for r in rows:
            w = _norm_wallet(chain_id, r.get("wallet") or "")
            tx = str(r.get("tx") or "").strip()
            kind = str(r.get("kind") or "").lower()
            if not w or not tx or kind not in ("add", "remove"):
                continue
            ts = int(r.get("at") or now)
            usd = float(r["usd"]) if r.get("usd") is not None else None
            lo = float(r["loPct"]) if r.get("loPct") is not None else None
            hi = float(r["hiPct"]) if r.get("hiPct") is not None else None
            conn.execute(
                """
                INSERT OR REPLACE INTO lp_events (tx, pool, wallet, kind, usd, lo_pct, hi_pct, ts, symbol)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (tx, pool, w, kind, usd, lo, hi, ts, symbol or ""),
            )
            touched.add(w)

        for w in touched:
            agg = conn.execute(
                """
                SELECT MIN(ts) AS first_seen, MAX(ts) AS last_seen,
                       COUNT(*) AS n_ev,
                       SUM(CASE WHEN kind='add' THEN 1 ELSE 0 END) AS n_add,
                       SUM(CASE WHEN kind='remove' THEN 1 ELSE 0 END) AS n_rem,
                       COUNT(DISTINCT pool) AS n_pools,
                       COALESCE(SUM(CASE WHEN kind='add' THEN usd ELSE 0 END), 0) AS add_usd,
                       COALESCE(SUM(CASE WHEN kind='remove' THEN usd ELSE 0 END), 0) AS rem_usd,
                       AVG(CASE WHEN usd > 0 THEN usd END) AS avg_usd,
                       AVG(CASE WHEN lo_pct IS NOT NULL AND hi_pct IS NOT NULL THEN ABS(hi_pct - lo_pct) END) AS avg_w
                FROM lp_events WHERE wallet = ?
                """,
                (w,),
            ).fetchone()
            top_p = [
                pr["sym"] or pr["pool"][:8]
                for pr in conn.execute(
                    "SELECT pool, MAX(symbol) AS sym, COUNT(*) AS c FROM lp_events WHERE wallet=? GROUP BY pool ORDER BY c DESC LIMIT 4",
                    (w,),
                ).fetchall()
            ]
            add_u = float(agg["add_usd"] or 0.0)
            rem_u = float(agg["rem_usd"] or 0.0)
            n_ev = int(agg["n_ev"] or 0)
            n_pools = int(agg["n_pools"] or 0)
            last_s = int(agg["last_seen"] or now)
            sc = _compute_local_score(add_u, rem_u, n_ev, n_pools, last_s, now)
            conn.execute(
                """
                INSERT OR REPLACE INTO wallets
                    (wallet, first_seen, last_seen, events_count, add_count, remove_count,
                     pools_count, add_usd, remove_usd, avg_size_usd, avg_width_pct, top_pools, score, updated_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    w,
                    int(agg["first_seen"] or now),
                    last_s,
                    n_ev,
                    int(agg["n_add"] or 0),
                    int(agg["n_rem"] or 0),
                    n_pools,
                    round(add_u, 2),
                    round(rem_u, 2),
                    round(float(agg["avg_usd"] or 0.0), 2),
                    round(float(agg["avg_w"]), 1) if agg["avg_w"] is not None else None,
                    json.dumps(top_p),
                    sc,
                    now,
                ),
            )
        conn.commit()
    finally:
        conn.close()
    return len(touched)


def _lookup_local_smart_wallets(data_dir: Path, chain_id: str, addrs: list[str]) -> dict[str, dict]:
    path = _local_wf_path(data_dir, chain_id)
    if not path.is_file() or not addrs:
        return {}
    clean = list(dict.fromkeys(_norm_wallet(chain_id, a) for a in addrs if a))
    if not clean:
        return {}
    out: dict[str, dict] = {}
    conn = None
    try:
        conn = _ro_connect(path)
        ph = ",".join("?" * len(clean))
        rows = conn.execute(
            f"""
            SELECT w.wallet, w.score, w.events_count, w.pools_count, w.add_usd, w.remove_usd,
                   l.label, l.starred
            FROM wallets w
            LEFT JOIN labels l ON l.wallet = w.wallet
            WHERE w.wallet IN ({ph})
            """,
            clean,
        ).fetchall()
        for r in rows:
            sc = float(r["score"]) if r["score"] is not None else None
            out[r["wallet"]] = {
                "score": round(sc, 1) if sc is not None else None,
                "grade": _grade(sc),
                "nPos": int(r["events_count"] or 0),
                "poolsCount": int(r["pools_count"] or 0),
                "addUsd": round(float(r["add_usd"] or 0.0), 2),
                "removeUsd": round(float(r["remove_usd"] or 0.0), 2),
                "label": r["label"] or "",
                "starred": bool(r["starred"]),
            }
    except Exception:
        pass
    finally:
        if conn is not None:
            conn.close()
    return out


def label_local_wallet(data_dir: Path, chain_id: str, wallet: str, label: str = "", starred: bool | None = None, notes: str = "") -> dict:
    """Save a custom label or star on a Solana or BNB wallet in local wallet_finder.db."""
    if chain_id not in ("solana", "bnb", "ink", "xlayer"):
        return {"ok": False, "error": f"Label untuk {chain_id} dikelola di {chain_id}-wallet-finder."}
    w = _norm_wallet(chain_id, wallet)
    if not w:
        return {"ok": False, "error": "Alamat wallet kosong."}
    path = _local_wf_path(data_dir, chain_id)
    conn = _init_local_wf(path)
    try:
        cur = conn.execute("SELECT label, notes, starred FROM labels WHERE wallet = ?", (w,)).fetchone()
        new_lbl = label.strip() if label is not None else (cur["label"] if cur else "")
        new_notes = notes.strip() if notes else (cur["notes"] if cur else "")
        new_star = int(starred) if starred is not None else (int(cur["starred"]) if cur else 0)
        conn.execute(
            "INSERT OR REPLACE INTO labels (wallet, label, notes, starred, updated_at) VALUES (?, ?, ?, ?, ?)",
            (w, new_lbl, new_notes, new_star, int(time.time())),
        )
        conn.commit()
    finally:
        conn.close()
    return {"ok": True, "chain": chain_id, "wallet": w, "label": new_lbl, "starred": bool(new_star)}


# ── Solana Meteora DLMM LP Tape Scanner ──────────────────────────────────────


def _solana_rpc_url() -> str:
    url = (os.environ.get("SOLANA_RPC_URL") or "").strip()
    if url:
        return url
    hk = (os.environ.get("HELIUS_API_KEY") or "").strip()
    if hk:
        return f"https://mainnet.helius-rpc.com/?api-key={hk}"
    return "https://api.mainnet-beta.solana.com"


def parse_solana_dlmm_tx(tx_obj: dict, pool: str, token_mint: str | None, price_usd: float | None, sol_usd: float, me: str | None) -> dict | None:
    """Parse one Solana jsonParsed transaction into an LP tape row if it adds/removes Meteora DLMM liquidity."""
    if not isinstance(tx_obj, dict):
        return None
    meta = tx_obj.get("meta") or {}
    if meta.get("err") is not None:
        return None
    logs = meta.get("logMessages") or []
    log_blob = "\n".join(str(x) for x in logs)
    if METEORA_DLMM_PROGRAM not in log_blob:
        return None

    has_add = any(k in log_blob for k in ("Instruction: AddLiquidity", "Instruction: InitializePosition"))
    has_rem = any(k in log_blob for k in ("Instruction: RemoveLiquidity", "Instruction: RemoveAllLiquidity"))
    if not has_add and not has_rem:
        return None
    kind = "add" if (has_add and not has_rem) else ("remove" if (has_rem and not has_add) else "add")

    msg = (tx_obj.get("transaction") or {}).get("message") or {}
    keys = msg.get("accountKeys") or []
    if not keys:
        return None
    first = keys[0]
    wallet = first.get("pubkey") if isinstance(first, dict) else str(first)
    sigs = (tx_obj.get("transaction") or {}).get("signatures") or []
    sig = sigs[0] if sigs else ""

    # Compute signer's net SOL & token balance change
    pre_sol = (meta.get("preBalances") or [0])[0]
    post_sol = (meta.get("postBalances") or [0])[0]
    fee = int(meta.get("fee") or 0)
    d_sol = abs((post_sol - pre_sol + fee) / 1e9)

    tok_pre: dict[str, float] = {}
    tok_post: dict[str, float] = {}
    for b in meta.get("preTokenBalances") or []:
        if b.get("owner") == wallet:
            m = b.get("mint") or ""
            amt = float((b.get("uiTokenAmount") or {}).get("uiAmount") or 0.0)
            tok_pre[m] = tok_pre.get(m, 0.0) + amt
    for b in meta.get("postTokenBalances") or []:
        if b.get("owner") == wallet:
            m = b.get("mint") or ""
            amt = float((b.get("uiTokenAmount") or {}).get("uiAmount") or 0.0)
            tok_post[m] = tok_post.get(m, 0.0) + amt

    # WSOL delta
    d_wsol = abs(tok_post.get(SOL_MINT, 0.0) - tok_pre.get(SOL_MINT, 0.0))
    sol_moved = max(d_sol, d_wsol)

    # Non-SOL token delta
    tok_moved = 0.0
    if token_mint:
        tok_moved = abs(tok_post.get(token_mint, 0.0) - tok_pre.get(token_mint, 0.0))
    else:
        for m in set(tok_pre) | set(tok_post):
            if m != SOL_MINT:
                tok_moved = max(tok_moved, abs(tok_post.get(m, 0.0) - tok_pre.get(m, 0.0)))

    usd = 0.0
    if sol_moved > 0.005 and sol_usd:
        usd += sol_moved * sol_usd
    if tok_moved > 0 and price_usd:
        usd += tok_moved * price_usd
    usd_out = round(usd, 2) if usd > 0.5 else None

    return {
        "kind": kind,
        "wallet": wallet,
        "me": bool(me and wallet == me),
        "usd": usd_out,
        "approx": False,
        "loPct": None,
        "hiPct": None,
        "full": False,
        "tx": sig,
        "block": int(tx_obj.get("slot") or 0),
        "at": int(tx_obj.get("blockTime") or 0) or None,
    }


def _scan_solana_tape(
    data_dir: Path,
    pool_id: str,
    hours: float,
    pool_row: dict | None,
    me: str | None,
    limit: int = 35,
) -> dict:
    now = time.time()
    if _offline():
        return {
            "ok": True, "chain": "solana", "pool": pool_id, "hours": hours, "t": now,
            "source": "Solana DLMM (offline)", "rows": [], "addUsd": 0.0, "removeUsd": 0.0,
            "wallets": 0, "smartCount": 0, "note": "LP_OFFLINE aktif.",
        }
    rpc = _solana_rpc_url()
    since_ts = int(now - hours * 3600)
    try:
        resp = _rpc_post(rpc, {
            "jsonrpc": "2.0", "id": 1, "method": "getSignaturesForAddress",
            "params": [pool_id, {"limit": limit}],
        }, timeout=12.0)
        sigs_raw = resp.get("result") or []
    except Exception as exc:
        return {"ok": False, "chain": "solana", "pool": pool_id, "hours": hours, "rows": [], "error": f"Solana RPC gagal: {str(exc)[:140]}"}

    sigs = [
        s["signature"]
        for s in sigs_raw
        if s.get("err") is None and (s.get("blockTime") is None or int(s["blockTime"]) >= since_ts)
    ][:25]

    token_mint = (pool_row or {}).get("token")
    price_usd = float((pool_row or {}).get("priceUsd") or 0.0) or None
    sol_usd = float((pool_row or {}).get("quoteUsd") or 150.0)
    symbol = str((pool_row or {}).get("symbol") or "")

    rows: list[dict] = []
    # Fetch parsed transactions in small batches of 8
    for i in range(0, len(sigs), 8):
        chunk = sigs[i : i + 8]
        batch_req = [
            {
                "jsonrpc": "2.0", "id": idx + 1, "method": "getTransaction",
                "params": [sig, {"encoding": "jsonParsed", "maxSupportedTransactionVersion": 0}],
            }
            for idx, sig in enumerate(chunk)
        ]
        try:
            batch_res = _rpc_post(rpc, batch_req, timeout=15.0)
            if isinstance(batch_res, dict):
                batch_res = [batch_res]
        except Exception:
            continue
        for item in batch_res or []:
            tx_obj = (item or {}).get("result")
            parsed = parse_solana_dlmm_tx(tx_obj, pool_id, token_mint, price_usd, sol_usd, me)
            if parsed:
                rows.append(parsed)

    rows.sort(key=lambda x: x.get("at") or 0, reverse=True)
    record_local_events(data_dir, "solana", pool_id, symbol, rows)
    smart_map = _lookup_local_smart_wallets(data_dir, "solana", [r["wallet"] for r in rows if r.get("wallet")])
    for r in rows:
        r["smart"] = smart_map.get(r["wallet"]) if r.get("wallet") else None

    adds = [x["usd"] for x in rows if x["kind"] == "add" and x["usd"]]
    rems = [x["usd"] for x in rows if x["kind"] == "remove" and x["usd"]]
    smart_cnt = len({x["wallet"] for x in rows if x.get("wallet") and x.get("smart") and (x["smart"].get("score") or 0) >= 50})
    return {
        "ok": True,
        "chain": "solana",
        "pool": pool_id,
        "hours": hours,
        "t": now,
        "source": "Solana RPC + Meteora DLMM",
        "rows": rows,
        "addUsd": round(sum(adds), 2),
        "removeUsd": round(sum(rems), 2),
        "wallets": len({x["wallet"] for x in rows if x["wallet"]}),
        "smartCount": smart_cnt,
        "note": "Solana Meteora DLMM: transaksi Add/Remove Liquidity terbaru dari RPC, otomatis tersimpan ke Solana Wallet Finder.",
    }


# ── BNB Chain V3/V4 LP Tape Scanner ──────────────────────────────────────────


# What differs per chain for the same scan. Ink makes one block a second; only its second public node
# takes 10,000-block eth_getLogs calls, so that node leads there.
_TAPE_CHAINS = {
    "bnb": {"name": "BNB", "spb": 0.75, "span": 8_000, "spanOwnRpc": 28_800, "chunk": 2_000, "dq": 18},   # BSC USDT/USDC/WBNB are all 18 decimals
    "ink": {"name": "Ink", "spb": 1.0, "span": 43_200, "spanOwnRpc": 43_200, "chunk": 10_000, "dq": 18},
    "xlayer": {"name": "X Layer", "spb": 1.0, "span": 3_600, "spanOwnRpc": 3_600, "chunk": 100, "dq": 18},      # its nodes give 100 blocks of logs at a time
}


def _ink_rpcs(cid: str = "ink") -> list[str]:
    from importlib import import_module
    return import_module(cid + "_terminal.chain").urls(logs=True)


def _bnb_rpcs() -> list[str]:
    custom = (os.environ.get("BNB_RPC_URL") or "").strip()
    base = list(chains.CHAINS["bnb"]["contracts"]["rpcs"])
    return [u for u in ([custom] + base) if u]


def _evm_rpc_try(rpcs: list[str], method: str, params: list, timeout: float = 10.0) -> Any:
    last_err = None
    for url in rpcs:
        try:
            res = _rpc_post(url, {"jsonrpc": "2.0", "id": 1, "method": method, "params": params}, timeout=timeout)
            if isinstance(res, dict) and "error" in res:
                last_err = RuntimeError(str(res["error"]))
                continue
            return res.get("result")
        except Exception as exc:
            last_err = exc
    raise last_err or RuntimeError("no RPC available")


def _evm_get_logs_chunked(rpcs: list[str], address: str, topics: list, start: int, end: int, chunk: int = 2000) -> list[dict]:
    ask = lambda lo, hi: _evm_rpc_try(rpcs, "eth_getLogs", [{"address": address, "topics": topics, "fromBlock": hex(lo), "toBlock": hex(hi)}], timeout=12.0) or []
    if chunk <= 100:                              # X Layer: many small questions, so a few at a time, and none may go missing
        def one(lo: int) -> list[dict]:
            for pause in (0.5, 2):
                try:
                    return ask(lo, min(end, lo + chunk - 1))
                except Exception:
                    time.sleep(pause)
            return ask(lo, min(end, lo + chunk - 1))
        with ThreadPoolExecutor(max_workers=4) as ex:
            return [x for got in ex.map(one, range(start, end + 1, chunk)) for x in got]
    out: list[dict] = []
    cur = start
    step = chunk
    while cur <= end:
        hi = min(end, cur + step - 1)
        try:
            out.extend(ask(cur, hi))
            cur = hi + 1
        except Exception:
            if step > 250:
                step = step // 2
            else:
                cur = hi + 1
    return out


def decode_evm_lp_log(log: dict, is_v4: bool) -> dict | None:
    """Decode one V3 Mint/Burn or V4 ModifyLiquidity log."""
    t = log.get("topics") or []
    w = _evm_words(log.get("data") or "0x")
    base = {
        "tx": log.get("transactionHash"),
        "block": int(log.get("blockNumber") or "0x0", 16),
        "logIndex": int(log.get("logIndex") or "0x0", 16),
    }
    if is_v4:
        if len(t) < 2 or t[0].lower() != T_MODIFY.lower() or len(w) < 3:
            return None
        lo, hi = _evm_int(w[0], 24, True), _evm_int(w[1], 24, True)
        d = _evm_int(w[2], 256, True)
        if d == 0:
            return None
        return {**base, "kind": "add" if d > 0 else "remove", "tickLower": lo, "tickUpper": hi, "liquidity": abs(d)}
    if len(t) < 4:
        return None
    lo, hi = _evm_int(t[2][2:], 24, True), _evm_int(t[3][2:], 24, True)
    t0 = t[0].lower()
    if t0 == T_MINT.lower() and len(w) >= 4:
        liq, a0, a1 = _evm_int(w[1]), _evm_int(w[2]), _evm_int(w[3])
        kind = "add"
    elif t0 == T_BURN.lower() and len(w) >= 3:
        liq, a0, a1 = _evm_int(w[0]), _evm_int(w[1]), _evm_int(w[2])
        kind = "remove"
    else:
        return None
    if liq == 0:
        return None
    return {**base, "kind": kind, "tickLower": lo, "tickUpper": hi, "liquidity": liq, "amount0": a0, "amount1": a1}


def _load_txfrom(path: Path) -> dict[str, str]:
    try:
        return json.loads(path.read_text()) if path.exists() else {}
    except Exception:
        return {}


def _save_txfrom(path: Path, cache: dict[str, str]) -> None:
    if len(cache) > 15000:
        cache = dict(list(cache.items())[-8000:])
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(cache))
    except OSError:
        pass


def _scan_bnb_tape(
    data_dir: Path,
    pool_id: str,
    hours: float,
    pool_row: dict | None,
    me: str | None,
    limit: int = 35,
    cid: str = "bnb",
) -> dict:
    now, spec = time.time(), _TAPE_CHAINS[cid]
    if _offline():
        return {
            "ok": True, "chain": cid, "pool": pool_id, "hours": hours, "t": now,
            "source": f"{spec['name']} RPC (offline)", "rows": [], "addUsd": 0.0, "removeUsd": 0.0,
            "wallets": 0, "smartCount": 0, "note": "LP_OFFLINE aktif.",
        }
    rpcs = _bnb_rpcs() if cid == "bnb" else _ink_rpcs(cid)
    is_v4 = len(pool_id) == 66 and pool_id.startswith("0x")
    try:
        head = int(_evm_rpc_try(rpcs, "eth_blockNumber", []), 16)
    except Exception as exc:
        return {"ok": False, "chain": cid, "pool": pool_id, "hours": hours, "rows": [], "error": f"{spec['name']} RPC gagal: {str(exc)[:140]}"}

    # BSC block time ~0.75s; cap span to 10,000 blocks (~2h on public RPC, full 6h if custom RPC)
    spb = spec["spb"]
    max_span = spec["spanOwnRpc"] if os.environ.get(chains.CHAINS[cid]["envRpc"]) else spec["span"]
    span = min(max_span, max(400, int(hours * 3600 / spb)))
    start = max(1, head - span)

    if is_v4:
        pm = chains.CHAINS[cid]["contracts"]["v4PoolManager"]
        logs = _evm_get_logs_chunked(rpcs, pm, [T_MODIFY, pool_id], start, head, spec["chunk"])
    else:
        logs = _evm_get_logs_chunked(rpcs, pool_id, [[T_MINT, T_BURN]], start, head, spec["chunk"])

    decoded = [e for e in (decode_evm_lp_log(lg, is_v4) for lg in logs) if e]
    decoded.sort(key=lambda e: (e["block"], e["logIndex"]), reverse=True)
    decoded = decoded[:limit]

    tx_path = Path(data_dir) / cid / "txfrom.json"
    txfrom = _load_txfrom(tx_path)
    need = [e["tx"] for e in decoded if e.get("tx") and e["tx"] not in txfrom][:_MAX_TX_LOOKUPS]
    for h in need:
        try:
            tx = _evm_rpc_try(rpcs, "eth_getTransactionByHash", [h], timeout=8.0) or {}
            if tx.get("from"):
                txfrom[h] = str(tx["from"]).lower()
        except Exception:
            continue
    if need:
        _save_txfrom(tx_path, txfrom)

    tick = (pool_row or {}).get("tick")
    key = (pool_row or {}).get("key") or {}
    quote = str((pool_row or {}).get("quote") or "").lower()
    q_is_0 = bool(quote and str(key.get("currency0") or "").lower() == quote)
    qusd = float((pool_row or {}).get("quoteUsd") or 1.0)
    tusd = float((pool_row or {}).get("priceUsd") or 0.0)
    dt = int((pool_row or {}).get("decimals") or 18)
    dq = int((pool_row or {}).get("quoteDecimals") or spec["dq"])
    symbol = str((pool_row or {}).get("symbol") or "")

    rows = []
    for e in decoded:
        a0 = e.get("amount0")
        a1 = e.get("amount1")
        approx = False
        if a0 is None and tick is not None:
            a0, a1 = _v3_amounts(e["liquidity"], e["tickLower"], e["tickUpper"], int(tick))
            approx = True
        usd = None
        if a0 is not None and tusd > 0:
            aq, at = (a0, a1) if q_is_0 else (a1, a0)
            val = aq / (10 ** dq) * qusd + at / (10 ** dt) * tusd
            if val > 0:
                usd = round(val, 2)
        lo_pct, hi_pct, full = _tick_range_pct(e["tickLower"], e["tickUpper"], int(tick) if tick is not None else None, q_is_0)
        who = txfrom.get(e["tx"])
        est_ts = int(now - max(0, head - e["block"]) * spb)
        rows.append({
            "kind": e["kind"],
            "wallet": who,
            "me": bool(me and who and who == me.lower()),
            "usd": usd,
            "approx": approx,
            "loPct": lo_pct,
            "hiPct": hi_pct,
            "full": full,
            "tx": e["tx"],
            "block": e["block"],
            "at": est_ts,
        })

    record_local_events(data_dir, cid, pool_id, symbol, rows)
    smart_map = _lookup_local_smart_wallets(data_dir, cid, [r["wallet"] for r in rows if r.get("wallet")])
    for r in rows:
        r["smart"] = smart_map.get(r["wallet"]) if r.get("wallet") else None

    adds = [x["usd"] for x in rows if x["kind"] == "add" and x["usd"]]
    rems = [x["usd"] for x in rows if x["kind"] == "remove" and x["usd"]]
    smart_cnt = len({x["wallet"] for x in rows if x.get("wallet") and x.get("smart") and (x["smart"].get("score") or 0) >= 50})
    eff_hours = round(span * spb / 3600.0, 1)
    return {
        "ok": True,
        "chain": cid,
        "pool": pool_id,
        "hours": eff_hours,
        "t": now,
        "source": f"{spec['name']} RPC {'V4' if is_v4 else 'V3'}",
        "rows": rows,
        "addUsd": round(sum(adds), 2),
        "removeUsd": round(sum(rems), 2),
        "wallets": len({x["wallet"] for x in rows if x["wallet"]}),
        "smartCount": smart_cnt,
        "note": f"{spec['name']} V3/V4: Mint/Burn & ModifyLiquidity dari RPC, otomatis tersimpan ke {spec['name']} Wallet Finder.",
    }


# ── RH Live RPC Fallback (if rh-wallet-finder DB missing or stale) ───────────


def _scan_rh_live_tape(
    data_dir: Path,
    pool_id: str,
    hours: float,
    pool_row: dict | None,
    me: str | None,
    db_path: Path | None,
    limit: int = 35,
) -> dict | None:
    if _offline():
        return None
    try:
        from lp_terminal.adapters.rh import chain as r_chain
    except Exception:
        return None
    now = time.time()
    try:
        head = r_chain.block_number()
    except Exception:
        return None
    spb = 0.11
    span = min(150_000, max(5_000, int(hours * 3600 / spb)))
    start = max(1, head - span)
    try:
        logs = r_chain.get_logs(r_chain.POOL_MANAGER, [T_MODIFY, pool_id.lower()], start, head, chunk=10_000, pause=0.05)
    except Exception:
        return None
    decoded = [e for e in (decode_evm_lp_log(lg, True) for lg in logs) if e]
    decoded.sort(key=lambda e: (e["block"], e["logIndex"]), reverse=True)
    decoded = decoded[:limit]

    tx_path = Path(data_dir) / "rh" / "txfrom.json"
    txfrom = _load_txfrom(tx_path)
    need = [e["tx"] for e in decoded if e.get("tx") and e["tx"] not in txfrom][:_MAX_TX_LOOKUPS]
    for h in need:
        try:
            tx = r_chain.rpc("eth_getTransactionByHash", [h]) or {}
            if tx.get("from"):
                txfrom[h] = str(tx["from"]).lower()
        except Exception:
            continue
    if need:
        _save_txfrom(tx_path, txfrom)

    tick = (pool_row or {}).get("tick")
    key = (pool_row or {}).get("key") or {}
    quote = str((pool_row or {}).get("quote") or "").lower()
    q_is_0 = bool(quote and str(key.get("currency0") or "").lower() == quote)
    qusd = float((pool_row or {}).get("quoteUsd") or 1.0)
    tusd = float((pool_row or {}).get("priceUsd") or 0.0)
    dt = int((pool_row or {}).get("decimals") or 18)
    dq = 6 if (pool_row or {}).get("quoteSymbol") == "USDG" else 18
    smart_map = _lookup_external_smart_wallets(db_path, [txfrom.get(e["tx"], "") for e in decoded])

    rows = []
    for e in decoded:
        usd = None
        if tick is not None and tusd > 0:
            a0, a1 = _v3_amounts(e["liquidity"], e["tickLower"], e["tickUpper"], int(tick))
            aq, at = (a0, a1) if q_is_0 else (a1, a0)
            val = aq / (10 ** dq) * qusd + at / (10 ** dt) * tusd
            if val > 0:
                usd = round(val, 2)
        lo_pct, hi_pct, full = _tick_range_pct(e["tickLower"], e["tickUpper"], int(tick) if tick is not None else None, q_is_0)
        who = txfrom.get(e["tx"])
        rows.append({
            "kind": e["kind"],
            "wallet": who,
            "me": bool(me and who and who == me.lower()),
            "usd": usd,
            "approx": True,
            "loPct": lo_pct,
            "hiPct": hi_pct,
            "full": full,
            "tx": e["tx"],
            "block": e["block"],
            "at": int(now - max(0, head - e["block"]) * spb),
            "smart": smart_map.get(who) if who else None,
        })

    adds = [x["usd"] for x in rows if x["kind"] == "add" and x["usd"]]
    rems = [x["usd"] for x in rows if x["kind"] == "remove" and x["usd"]]
    smart_cnt = len({x["wallet"] for x in rows if x.get("wallet") and x.get("smart") and (x["smart"].get("score") or 0) >= 50})
    return {
        "ok": True,
        "chain": "rh",
        "pool": pool_id,
        "hours": hours,
        "t": now,
        "source": "RH Live RPC" + (" + rh-wallet-finder tags" if db_path else ""),
        "rows": rows,
        "addUsd": round(sum(adds), 2),
        "removeUsd": round(sum(rems), 2),
        "wallets": len({x["wallet"] for x in rows if x["wallet"]}),
        "smartCount": smart_cnt,
        "note": "RH Uniswap V4 live ModifyLiquidity (tag Smart LP dari rh-wallet-finder).",
    }


# ── Public Entrypoint: Unified 4-Chain LP Tape ───────────────────────────────


def get_lp_tape(
    data_dir: Path,
    chain_id: str,
    pool_id: str,
    hours: float = 6.0,
    pool_row: dict | None = None,
    me: str | None = None,
    engines_mod: Any = None,
) -> dict:
    """Return unified LP Tape for any of the 4 chains (elysium, rh, solana, bnb, ink, xlayer)."""
    cid = str(chain_id or "elysium").lower()
    pid = str(pool_id or "").strip()
    hours = max(0.5, min(72.0, float(hours or 6.0)))
    if not pid:
        return {"ok": False, "chain": cid, "pool": "", "hours": hours, "rows": [], "error": "pool kosong"}

    ckey = (cid, pid.lower() if cid != "solana" else pid, hours)
    now = time.time()
    with _TAPE_LOCK:
        hit = _TAPE_CACHE.get(ckey)
    if hit and (now - hit["t"]) < _CACHE_TTL:
        return hit["data"]

    result: dict | None = None

    if cid == "elysium":
        ext_db = discover_wallet_finder_db("elysium")
        if engines_mod is not None and not _offline():
            eng = engines_mod.ensure_elysium()
            if eng is not None:
                row = eng._snapshot_row(pid.lower())
                if row:
                    try:
                        from lp_terminal.adapters.elysium import lptape as e_tape
                        if eng.STATE.get("tape") is None:
                            eng.STATE["tape"] = e_tape.Tape(Path(data_dir) / "elysium")
                        res = eng.STATE["tape"].pool(row, eng.STATE["ix"], hours=hours, me=me)
                        rows = res.get("rows") or []
                        smart_map = _lookup_external_smart_wallets(ext_db, [r.get("wallet") or "" for r in rows])
                        for r in rows:
                            w = str(r.get("wallet") or "").lower()
                            r["smart"] = smart_map.get(w) if w else None
                        smart_cnt = len({r["wallet"] for r in rows if r.get("wallet") and r.get("smart") and (r["smart"].get("score") or 0) >= 50})
                        result = {
                            "ok": True,
                            "chain": "elysium",
                            **res,
                            "source": "Elysium Live RPC" + (" + elysium-wallet-finder tags" if ext_db else ""),
                            "smartCount": smart_cnt,
                        }
                    except Exception:
                        result = None
        if result is None and ext_db is not None:
            result = _read_external_tape(ext_db, "elysium", pid, hours, pool_row, me)

    elif cid == "rh":
        ext_db = discover_wallet_finder_db("rh")
        db_res = _read_external_tape(ext_db, "rh", pid, hours, pool_row, me) if ext_db else None
        # Use rh-wallet-finder DB when fresh (<25 min old) or when live RPC unavailable
        if db_res and (db_res.get("rows") or (db_res.get("dbAgeMin") is not None and db_res["dbAgeMin"] <= 25)):
            result = db_res
        else:
            live = _scan_rh_live_tape(data_dir, pid, hours, pool_row, me, ext_db)
            result = live or db_res

    elif cid == "solana":
        result = _scan_solana_tape(data_dir, pid, hours, pool_row, me)

    elif cid == "bnb":
        result = _scan_bnb_tape(data_dir, pid, hours, pool_row, me)

    elif cid in ("ink", "xlayer"):
        result = _scan_bnb_tape(data_dir, pid.lower(), hours, pool_row, me, cid=cid)

    if result is None:
        result = {
            "ok": True,
            "chain": cid,
            "pool": pid,
            "hours": hours,
            "t": now,
            "source": cid,
            "rows": [],
            "addUsd": 0.0,
            "removeUsd": 0.0,
            "wallets": 0,
            "smartCount": 0,
            "note": "Belum ada data LP tape untuk pool ini.",
        }

    if result.get("ok"):
        with _TAPE_LOCK:
            _TAPE_CACHE[ckey] = {"t": now, "data": result}
    return result


# ── Public Entrypoint: Unified 4-Chain Smart Wallet Finder ───────────────────


def _solana_finder(db_path: Path, limit: int, now: float) -> dict:
    """solana-wallet-finder keeps one row per wallet and venue, with its own column names."""
    head = {"chain": "solana", "routed": True, "externalPort": 8504, "source": "solana-wallet-finder (wallets.db)"}
    conn = None
    try:
        conn = _ro_connect(db_path)
        total = int(conn.execute("SELECT COUNT(DISTINCT addr) FROM wallets").fetchone()[0])
        rows = [{"wallet": r["addr"], "score": round(r["score"], 1), "grade": _grade(r["score"]), "label": r["label"] or "", "starred": bool(r["starred"]),
                 "ref": r["ref"] or "", "nPos": r["n"], "nOpen": r["n_open"] or 0, "nClosed": r["n"] - (r["n_open"] or 0),
                 "pnlUsd": round(r["pnl"] or 0, 2), "feeUsd": round(r["fee"] or 0, 2), "depUsd": round(r["dep"] or 0, 2),
                 "winRate": round(r["wins"] / r["closed"] * 100, 1) if r["closed"] else None, "lastSeen": r["last_seen"]}
                for r in conn.execute("""
                    SELECT w.addr, MAX(w.score) AS score, MAX(w.last_seen) AS last_seen, l.label, l.starred, l.ref,
                           (SELECT COUNT(*) FROM positions p WHERE p.owner = w.addr) AS n,
                           (SELECT SUM(close_ts IS NULL) FROM positions p WHERE p.owner = w.addr) AS n_open,
                           (SELECT COUNT(*) FROM positions p WHERE p.owner = w.addr AND close_ts IS NOT NULL AND pnl_usd IS NOT NULL) AS closed,
                           (SELECT COUNT(*) FROM positions p WHERE p.owner = w.addr AND close_ts IS NOT NULL AND pnl_usd > 0) AS wins,
                           (SELECT SUM(pnl_usd) FROM positions p WHERE p.owner = w.addr AND close_ts IS NOT NULL) AS pnl,
                           (SELECT SUM(fee_usd) FROM positions p WHERE p.owner = w.addr) AS fee,
                           (SELECT SUM(dep_usd) FROM positions p WHERE p.owner = w.addr) AS dep
                    FROM wallets w LEFT JOIN labels l ON l.addr = w.addr WHERE w.score IS NOT NULL
                    GROUP BY w.addr ORDER BY COALESCE(l.starred, 0) DESC, score DESC LIMIT ?""", (limit,))]
        return {"ok": True, "connected": True, **head, "dbAgeMin": max(0, int((now - db_path.stat().st_mtime) / 60)), "totalWallets": total, "rows": rows,
                "note": f"Dibaca dari solana-wallet-finder ({total} wallet)."}
    except Exception as exc:
        return {"ok": False, "connected": False, **head, "rows": [], "error": str(exc)[:180]}
    finally:
        if conn is not None:
            conn.close()


def get_smart_wallets(data_dir: Path, chain_id: str, limit: int = 30) -> dict:
    """Return ranked Smart LP wallets: routed from external wallets.db (RH/Elysium) or built-in DB (Solana/BNB)."""
    cid = str(chain_id or "elysium").lower()
    limit = max(5, min(100, int(limit or 30)))
    now = time.time()

    db_path = discover_wallet_finder_db(cid)
    if cid == "solana" and db_path:
        return _solana_finder(db_path, limit, now)
    if cid in ("rh", "elysium") or (cid == "ink" and db_path):
        ext_port = {"rh": 8501, "elysium": 8502, "ink": 8503}[cid]
        repo_name = f"{cid}-wallet-finder"
        if not db_path:
            return {
                "ok": True,
                "chain": cid,
                "routed": True,
                "connected": False,
                "source": repo_name,
                "externalPort": ext_port,
                "totalWallets": 0,
                "rows": [],
                "note": f"Database {repo_name}/data/wallets.db belum ditemukan. Set env {'RH_WALLET_DB' if cid == 'rh' else 'ELYSIUM_WALLET_DB'} atau jalankan {repo_name}.",
            }
        conn = None
        try:
            conn = _ro_connect(db_path)
            total = int(conn.execute("SELECT COUNT(*) FROM wallets").fetchone()[0])
            age_min = max(0, int((now - db_path.stat().st_mtime) / 60))
            w_rows = conn.execute(
                """
                SELECT w.addr, w.score, w.n_pos, w.n_open, w.n_closed, w.last_seen,
                       l.label, l.starred, l.ref
                FROM wallets w
                LEFT JOIN labels l ON LOWER(l.addr) = LOWER(w.addr)
                WHERE w.score IS NOT NULL
                ORDER BY COALESCE(l.starred, 0) DESC, w.score DESC
                LIMIT ?
                """,
                (limit,),
            ).fetchall()
            addrs = [str(r["addr"]).lower() for r in w_rows]
            pnl_map: dict[str, dict] = {}
            if addrs:
                ph = ",".join("?" * len(addrs))
                for pr in conn.execute(
                    f"""
                    SELECT LOWER(owner) AS addr,
                           COUNT(*) AS n_val,
                           SUM(CASE WHEN pnl_usd > 0 THEN 1 ELSE 0 END) AS wins,
                           COALESCE(SUM(pnl_usd), 0) AS pnl_usd,
                           COALESCE(SUM(fee_usd), 0) AS fee_usd,
                           COALESCE(SUM(dep_usd), 0) AS dep_usd
                    FROM positions
                    WHERE LOWER(owner) IN ({ph}) AND valued = 1 AND launch = 0
                    GROUP BY LOWER(owner)
                    """,
                    addrs,
                ).fetchall():
                    nv = int(pr["n_val"] or 0)
                    pnl_map[pr["addr"]] = {
                        "pnlUsd": round(float(pr["pnl_usd"] or 0.0), 2),
                        "feeUsd": round(float(pr["fee_usd"] or 0.0), 2),
                        "depUsd": round(float(pr["dep_usd"] or 0.0), 2),
                        "winRate": round((int(pr["wins"] or 0) / nv) * 100.0, 1) if nv > 0 else None,
                    }
            rows = []
            for r in w_rows:
                addr = str(r["addr"]).lower()
                sc = round(float(r["score"]), 1) if r["score"] is not None else None
                pm = pnl_map.get(addr, {})
                rows.append({
                    "wallet": addr,
                    "score": sc,
                    "grade": _grade(sc),
                    "label": r["label"] or "",
                    "starred": bool(r["starred"]),
                    "ref": r["ref"] or "",
                    "nPos": int(r["n_pos"] or 0),
                    "nOpen": int(r["n_open"] or 0),
                    "nClosed": int(r["n_closed"] or 0),
                    "pnlUsd": pm.get("pnlUsd"),
                    "feeUsd": pm.get("feeUsd"),
                    "depUsd": pm.get("depUsd"),
                    "winRate": pm.get("winRate"),
                    "lastSeen": int(r["last_seen"] or 0) or None,
                })
            return {
                "ok": True,
                "chain": cid,
                "routed": True,
                "connected": True,
                "source": f"{repo_name} (wallets.db)",
                "externalPort": ext_port,
                "dbAgeMin": age_min,
                "totalWallets": total,
                "rows": rows,
                "note": f"Routed read-only dari {repo_name} ({total} wallet terindeks · buka full DNA di :{ext_port}).",
            }
        except Exception as exc:
            return {"ok": False, "chain": cid, "routed": True, "connected": False, "rows": [], "error": str(exc)[:180]}
        finally:
            if conn is not None:
                conn.close()

    # Built-in Wallet Finder for Solana & BNB
    path = _local_wf_path(data_dir, cid)
    if not path.is_file():
        return {
            "ok": True,
            "chain": cid,
            "routed": False,
            "builtin": True,
            "connected": True,
            "source": f"Built-in {cid.upper()} Wallet Finder",
            "totalWallets": 0,
            "rows": [],
            "note": f"Belum ada wallet {cid.upper()} terindeks. Klik 'Scan Top Pools' atau buka LP Tape di pool mana saja.",
        }
    conn = None
    try:
        conn = _ro_connect(path)
        total = int(conn.execute("SELECT COUNT(*) FROM wallets").fetchone()[0])
        age_min = max(0, int((now - path.stat().st_mtime) / 60))
        w_rows = conn.execute(
            """
            SELECT w.*, l.label, l.starred, l.notes
            FROM wallets w
            LEFT JOIN labels l ON l.wallet = w.wallet
            ORDER BY COALESCE(l.starred, 0) DESC, w.score DESC, (w.add_usd + w.remove_usd) DESC
            LIMIT ?
            """,
            (limit,),
        ).fetchall()
        rows = []
        for r in w_rows:
            sc = round(float(r["score"]), 1) if r["score"] is not None else 0.0
            try:
                top_p = json.loads(r["top_pools"] or "[]")
            except Exception:
                top_p = []
            rows.append({
                "wallet": r["wallet"],
                "score": sc,
                "grade": _grade(sc),
                "label": r["label"] or "",
                "starred": bool(r["starred"]),
                "notes": r["notes"] or "",
                "eventsCount": int(r["events_count"] or 0),
                "addCount": int(r["add_count"] or 0),
                "removeCount": int(r["remove_count"] or 0),
                "poolsCount": int(r["pools_count"] or 0),
                "addUsd": round(float(r["add_usd"] or 0.0), 2),
                "removeUsd": round(float(r["remove_usd"] or 0.0), 2),
                "netFlowUsd": round(float(r["add_usd"] or 0.0) - float(r["remove_usd"] or 0.0), 2),
                "avgSizeUsd": round(float(r["avg_size_usd"] or 0.0), 2),
                "avgWidthPct": r["avg_width_pct"],
                "topPools": top_p,
                "lastSeen": int(r["last_seen"] or 0) or None,
            })
        return {
            "ok": True,
            "chain": cid,
            "routed": False,
            "builtin": True,
            "connected": True,
            "source": f"Built-in {cid.upper()} Wallet Finder",
            "dbAgeMin": age_min,
            "totalWallets": total,
            "rows": rows,
            "note": f"{total} wallet LP {cid.upper()} terindeks dari on-chain LP Tape.",
        }
    except Exception as exc:
        return {"ok": False, "chain": cid, "routed": False, "builtin": True, "rows": [], "error": str(exc)[:180]}
    finally:
        if conn is not None:
            conn.close()


def scan_wallet_finder(
    data_dir: Path,
    chain_id: str,
    pool_rows: list[dict],
    hours: float = 6.0,
    max_pools: int = 5,
    me: str | None = None,
) -> dict:
    """Scan top active pools on Solana or BNB to populate/refresh the built-in Wallet Finder."""
    cid = str(chain_id or "").lower()
    if cid not in ("solana", "bnb", "ink", "xlayer"):
        return {
            "ok": True,
            "chain": cid,
            "scanned": 0,
            "note": f"{cid.upper()} sudah ter-routing ke {cid}-wallet-finder (wallets.db).",
            **get_smart_wallets(data_dir, cid),
        }
    targets = [r for r in (pool_rows or []) if r.get("pool")][:max(1, min(10, int(max_pools or 5)))]
    scanned = 0
    events_found = 0
    for pr in targets:
        res = get_lp_tape(data_dir, cid, str(pr["pool"]), hours=hours, pool_row=pr, me=me)
        if res.get("ok"):
            scanned += 1
            events_found += len(res.get("rows") or [])
    board = get_smart_wallets(data_dir, cid)
    return {**board, "scannedPools": scanned, "eventsFound": events_found}

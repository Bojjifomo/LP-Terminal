"""Meteora DLMM on Solana: the pool table with its verdicts, one wallet's positions, and what a close left behind.

LP Terminal and the old DLMM page both use this one copy."""
from __future__ import annotations

import json
import threading
import time
import urllib.request
from datetime import datetime, timezone

from . import DATA, api, exits, filters, node

DEX = "https://api.dexscreener.com/latest/dex/pairs/solana/"
POOL_TTL = 60          # seconds a pool scan is reused
LOG_EVERY = 15 * 60    # candidates.jsonl gets a full snapshot at most this often

_lock = threading.Lock()
_cache: dict = {}
_last_log = 0.0


def _get_json(url: str, timeout: int = 15):
    req = urllib.request.Request(url, headers={"User-Agent": "dlmm-terminal/1", "Accept": "application/json"})
    with api.urlopen(req, timeout=timeout) as r:
        return json.load(r)


def dex_market(ids: list[str]) -> dict:
    """DexScreener per pool: price changes, buys/sells, volume pace. A failed batch only costs those columns."""
    out = {}
    for i in range(0, len(ids), 30):
        try:
            d = _get_json(DEX + ",".join(ids[i:i + 30]), timeout=10)
        except Exception:
            continue
        for p in d.get("pairs") or []:
            pc, tx, vol = p.get("priceChange") or {}, p.get("txns") or {}, p.get("volume") or {}
            out[p.get("pairAddress")] = {
                "chg": {"5m": pc.get("m5"), "1h": pc.get("h1"), "6h": pc.get("h6"), "24h": pc.get("h24")},
                "buys24": (tx.get("h24") or {}).get("buys"), "sells24": (tx.get("h24") or {}).get("sells"),
                "vol1h": vol.get("h1"), "vol24": vol.get("h24"),
                "icon": (p.get("info") or {}).get("imageUrl"),
            }
    return out


def verdict(c: dict, m: dict | None) -> dict:
    """OPEN / CAREFUL / WAIT / SKIP from the spec gates and flags, plus reasons shown as ✓ / ✗.

    SKIP  a gate that won't change (SOL not in pair, bin step outside 20-250)
    WAIT  a gate that can change (pool too young, fee APR too low; size vs TVL only if configured)
    CAREFUL  gates pass, some flag shows
    OPEN  gates pass, no flags
    Market signals (volume pace, buyers vs sellers) are context only: the spec found
    no entry signal that held up on unseen tokens, so they never change the level.
    """
    hard = [g for g in c["gatesFailed"] if g.startswith(("solQuoted", "binStep"))]
    level = "SKIP" if hard else "WAIT" if c["gatesFailed"] else "CAREFUL" if c["flags"] else "OPEN"
    bad = [{"ok": False, "text": g} for g in c["gatesFailed"]] + [{"ok": False, "text": f, "flag": True} for f in c["flags"]]
    good = []
    if not c["gatesFailed"]:
        good.append({"ok": True, "text": f"Gates pass: fee APR {c['feeApr24h']:,.0f}% · {c['sizeVsTvlPct']}% of TVL · {c['poolAgeHours']:.1f}h old"})
    info = []
    if m:
        v1, v24 = m.get("vol1h") or 0, m.get("vol24") or 0
        if v24 and v1 * 24 >= 1.5 * v24:
            info.append({"ok": True, "text": f"Volume picking up: last hour runs {v1 * 24 / v24:.1f}x the 24h pace"})
        elif v24 and v1 * 24 <= 0.4 * v24:
            info.append({"ok": False, "text": f"Quiet: last hour runs {v1 * 24 / v24:.1f}x the 24h pace"})
        b, s = m.get("buys24") or 0, m.get("sells24") or 0
        if b + s >= 50:
            share = b / (b + s) * 100
            if share >= 55:
                info.append({"ok": True, "text": f"Buyers lead: {share:.0f}% of 24h trades are buys"})
            elif share <= 45:
                info.append({"ok": False, "text": f"Sellers lead: {100 - share:.0f}% of 24h trades are sells"})
    score = len(good) + sum(1 for x in info if x["ok"]) - len(bad) - sum(1 for x in info if not x["ok"])
    return {"level": level, "score": score, "reasons": bad + good, "info": info}


def _build_rows(snaps: list[dict], cfg: dict):
    """Meteora pool snapshots -> table rows (spec v1 verdict, fees per window, DexScreener moves)."""
    market = dex_market([p["address"] for p in snaps])
    now = datetime.now(timezone.utc)
    out = []
    for snap in snaps:
        m = market.get(snap["address"])
        c = filters.evaluate(snap, [], cfg, now, changes=(m or {}).get("chg"))
        v = verdict(c, m)
        tvl = snap.get("tvl") or 0
        fees, vol = snap.get("fees") or {}, snap.get("volume") or {}
        out.append({
            **{k: c[k] for k in ("pool", "name", "symbol", "tokenMint", "solSide", "poolAgeHours", "tvlUsd", "feeApr1h",
                                 "feeApr24h", "volTvl24h", "volMcap24h", "mcapUsd", "priceChg1h", "priceChg6h", "priceChg24h", "binStep",
                                 "baseFeePct", "sizeVsTvlPct", "holders", "priceSol", "gatesFailed", "flags", "plan", "solUsd")},
            "vol24": vol.get("24h") or 0, "vol1h": vol.get("1h") or 0,
            # fees per window, and the same as % of TVL per day at that window's pace
            "fees": {w: fees.get(w) or 0 for w in ("1h", "4h", "24h")},
            "feePctDay": {w: (fees.get(w) or 0) / tvl * 100 * 24 / h if tvl else 0 for w, h in (("1h", 1), ("4h", 4), ("24h", 24))},
            "chg5m": ((m or {}).get("chg") or {}).get("5m"), "icon": (m or {}).get("icon"),
            "priceUsd": filters.token_of(snap).get("price") if filters.sol_side(snap) else None,
            "verdict": v,
        })
    return out, market, now


def token_pools(cfg: dict, mint: str) -> dict:
    """Every Meteora DLMM pool of one token against SOL, without the list's TVL / fee prefilter
    (the list hides a token's quieter pools), deepest first. Cached two minutes."""
    key = ("token", mint)
    with _lock:
        hit = _cache.get(key)
        if hit and time.time() - hit["t"] < 120:
            return hit["data"]
    snaps, seen = [], set()
    for f in (f"token_x={mint} && token_y={api.SOL_MINT}", f"token_x={api.SOL_MINT} && token_y={mint}"):
        for r in api.list_pools(f"is_blacklisted=false && {f}", sort_by="tvl:desc", page=1, page_size=50):
            if r["address"] not in seen:
                seen.add(r["address"])
                snaps.append(r)
    rows, _, _ = _build_rows(snaps, cfg) if snaps else ([], None, None)
    rows.sort(key=lambda r: -(r.get("tvlUsd") or 0))
    # The token's pools on other venues (pump.fun / PumpSwap / Raydium / DAMM): context only, the terminal LPs on DLMM.
    other = []
    try:
        for p in _get_json("https://api.dexscreener.com/token-pairs/v1/solana/" + mint, timeout=10) or []:
            if p.get("pairAddress") in seen:
                continue
            liq = (p.get("liquidity") or {}).get("usd") or 0
            other.append({"pair": p.get("pairAddress"), "dex": p.get("dexId"), "labels": p.get("labels") or [],
                          "quote": (p.get("quoteToken") or {}).get("symbol"), "liqUsd": liq,
                          "vol24": (p.get("volume") or {}).get("h24") or 0, "url": p.get("url")})
    except Exception:
        pass
    other = sorted([o for o in other if o["liqUsd"] >= 100 or o["vol24"] >= 100], key=lambda o: -o["liqUsd"])[:8]
    data = {"t": time.time(), "mint": mint, "rows": rows, "other": other}
    with _lock:
        _cache[key] = {"t": time.time(), "data": data}
    return data


def pool_rows(cfg: dict, min_tvl: float, force: bool = False) -> dict:
    global _last_log
    key = ("pools", min_tvl)
    with _lock:
        hit = _cache.get(key)
        if hit and not force and time.time() - hit["t"] < POOL_TTL:
            return hit["data"]
    s = cfg["scan"]
    min_ratio = cfg["gates"]["minFeeApr24hPct"] / 365 / 4   # wide prefilter: WAIT rows are worth seeing too
    base = f"is_blacklisted=false && tvl>={max(min_tvl, s['prefilterMinTvlUsd'])} && fee_tvl_ratio_24h>={min_ratio:.4f}"
    snaps, seen = [], set()
    for side in ("token_y", "token_x"):
        for page in range(1, s["pages"] + 1):
            rows = api.list_pools(f"{base} && {side}={api.SOL_MINT}", page=page, page_size=s["pageSize"])
            for r in rows:
                if r["address"] not in seen:
                    seen.add(r["address"])
                    snaps.append(r)
            if len(rows) < s["pageSize"]:
                break
    out, market, now = _build_rows(snaps, cfg)
    data = {"t": time.time(), "rows": out, "solUsd": next((r["solUsd"] for r in out if r["solUsd"]), None),
            "maxPositionSol": filters.max_position_sol(cfg), "sizeSol": filters.planned_size_sol(cfg)}
    with _lock:
        _cache[key] = {"t": time.time(), "data": data}
    if time.time() - _last_log >= LOG_EVERY:   # spec section 5: log every candidate, skipped ones too
        _last_log = time.time()
        for snap in snaps:
            m = market.get(snap["address"])
            c = filters.evaluate(snap, [], cfg, now, changes=(m or {}).get("chg"))
            c["source"] = "web"
            append("candidates.jsonl", c)
    return data


KEEP_MINTS = {"So11111111111111111111111111111111111111112", "EPjFWdd5AufqSSqeM2qN1xzybapC8G4wEGGkZwyTDt1v",
              "Es9vMFrzaCERmJfrF4H2FYD4KCoNkY11McCe8BenwNYB"}


def _rpc(method: str, params: list):
    body = json.dumps({"jsonrpc": "2.0", "id": 1, "method": method, "params": params}).encode()
    req = urllib.request.Request(node.PUBLIC_RPC, data=body, headers={"Content-Type": "application/json", "User-Agent": "dlmm-terminal/1"})
    with api.urlopen(req, timeout=15) as r:
        return json.load(r)["result"]


def leftovers(wallet: str) -> dict:
    """Tokens in the wallet that are not SOL / USDC / USDT (what a close left behind), with their
    value from DexScreener, biggest first. Read on the public node: no Helius quota."""
    held: dict = {}
    for prog in ("TokenkegQfeZyiNwAJbNbGKPFXCWuBvf9Ss623VQ5DA", "TokenzQdBNbLqP5VEhdkAS6EPFLC1PHnBqCXEpPxuEb"):
        res = _rpc("getTokenAccountsByOwner", [wallet, {"programId": prog}, {"encoding": "jsonParsed", "commitment": "confirmed"}])
        for a in res.get("value") or []:
            info = a["account"]["data"]["parsed"]["info"]
            amt = info["tokenAmount"]
            if info["mint"] in KEEP_MINTS or int(amt["amount"]) == 0:
                continue
            h = held.setdefault(info["mint"], {"mint": info["mint"], "raw": 0, "ui": 0.0, "decimals": amt["decimals"]})
            h["raw"] += int(amt["amount"])
            h["ui"] += float(amt.get("uiAmount") or 0)
    mints = list(held)
    for i in range(0, len(mints), 30):
        try:
            for p in _get_json("https://api.dexscreener.com/tokens/v1/solana/" + ",".join(mints[i:i + 30]), timeout=10) or []:
                t = held.get((p.get("baseToken") or {}).get("address"))
                liq = (p.get("liquidity") or {}).get("usd") or 0
                if t is not None and liq >= t.get("_liq", -1):
                    t.update(symbol=(p.get("baseToken") or {}).get("symbol"), priceUsd=float(p.get("priceUsd") or 0), _liq=liq)
        except Exception:
            pass
    rows = []
    for t in held.values():
        t.pop("_liq", None)
        t["valueUsd"] = t["ui"] * t["priceUsd"] if t.get("priceUsd") else None
        rows.append(t)
    rows.sort(key=lambda t: -(t["valueUsd"] or 0))
    priced = [t for t in rows if t["valueUsd"] is not None]
    total = {"count": len(rows), "valueUsd": sum(t["valueUsd"] for t in priced),
             "dust": sum(1 for t in priced if t["valueUsd"] < 0.10), "unpriced": len(rows) - len(priced),
             "worth": sum(1 for t in priced if t["valueUsd"] >= 0.10)}
    return {"wallet": wallet, "rows": rows, "total": total, "sales": recent_sales()}


def recent_sales(n: int = 8) -> list[dict]:
    try:
        lines = (DATA / "swaps.jsonl").read_text().splitlines()[-n:]
        return [json.loads(l) for l in reversed(lines)]
    except (OSError, ValueError):
        return []


def wallet_sol(wallet: str) -> float | None:
    """SOL balance on the public node (reads never spend the Helius quota)."""
    body = json.dumps({"jsonrpc": "2.0", "id": 1, "method": "getBalance", "params": [wallet, {"commitment": "confirmed"}]}).encode()
    req = urllib.request.Request(node.PUBLIC_RPC, data=body, headers={"Content-Type": "application/json", "User-Agent": "dlmm-terminal/1"})
    try:
        with api.urlopen(req, timeout=10) as r:
            return json.load(r)["result"]["value"] / 1e9
    except Exception:
        return None


def append(name: str, row: dict) -> None:
    DATA.mkdir(exist_ok=True)
    with open(DATA / name, "a") as f:
        f.write(json.dumps(row, default=str) + "\n")


def ticks_for_wallet(wallet: str, now: float, pools: list[dict] | None = None):
    """`pools`: an open_portfolio answer the caller already has, so it is not asked for twice."""
    for p in api.open_portfolio(wallet) if pools is None else pools:
        side = "y" if p.get("tokenYMint") == api.SOL_MINT else "x" if p.get("tokenXMint") == api.SOL_MINT else None
        if side is None:
            continue
        symbol = p["tokenX"] if side == "y" else p["tokenY"]
        for pos in api.position_pnl(p["poolAddress"], wallet, "open"):
            lo, hi = float(pos["minPrice"]), float(pos["maxPrice"])
            lo, hi = (lo, hi) if side == "y" else (1 / hi, 1 / lo)
            price = filters.to_token_in_sol(float(pos.get("poolActivePrice") or p.get("poolPrice") or 0), side)
            pnl = pos.get("pnlSolPctChange") or pos.get("pnlPctChange") or 0
            dep_tok = (pos.get("allTimeDeposits") or {}).get("tokenX" if side == "y" else "tokenY") or {}
            yield exits.Tick(position=pos["positionAddress"], pool=p["poolAddress"], symbol=symbol, now=now,
                             created_at=pos.get("createdAt"), pnl_pct=float(pnl),
                             pnl_sol=float(pos["pnlSol"]) if pos.get("pnlSol") else None,
                             price=price, range_min=lo, range_max=hi,
                             sol_only=float(dep_tok.get("amount") or 0) == 0)


def portfolio(wallet: str, cfg: dict) -> dict:
    now = time.time()
    state_file = DATA / "web_monitor_state.json"
    try:
        states = json.loads(state_file.read_text())
    except Exception:
        states = {}
    meta = {p["poolAddress"]: p for p in api.open_portfolio(wallet)}
    rows, seen = [], set()
    for t in ticks_for_wallet(wallet, now, list(meta.values())):
        seen.add(t.position)
        st = exits.State.from_dict(states.get(t.position))
        ev = exits.evaluate(t, st, cfg["exits"])
        states[t.position] = st.to_dict()
        p = meta.get(t.pool, {})
        rows.append({
            "position": t.position, "pool": t.pool, "symbol": t.symbol, "pnlPct": t.pnl_pct, "pnlSol": t.pnl_sol,
            "peakPnlPct": st.peak_pnl, "solOnly": t.sol_only,
            "priceVsTopPct": (t.price / t.range_max - 1) * 100 if t.range_max else None,
            "rangeBottomPct": (t.range_min / t.range_max - 1) * 100 if t.range_max else None,
            "inRange": t.range_min <= t.price <= t.range_max, "below": t.price < t.range_min,
            "heldMin": (now - t.created_at) / 60 if t.created_at else None,
            "events": ev, "binStep": p.get("binStep"),
            "poolBalancesSol": p.get("balancesSol"), "poolUnclaimedSol": p.get("unclaimedFeesSol"),
            "poolPnlSol": p.get("pnlSol"), "poolDepositSol": p.get("totalDepositSol"),
            "poolPnlPct": p.get("pnlSolPctChange") if p.get("pnlSolPctChange") is not None else p.get("pnlPctChange"),
            "rangeMax": t.range_max, "rangeMin": t.range_min, "price": t.price,
        })
    for gone in set(states) - seen:
        states.pop(gone)
    DATA.mkdir(exist_ok=True)
    state_file.write_text(json.dumps(states))
    pools = list(meta.values())
    f = lambda k: sum(float(p.get(k) or 0) for p in pools)
    return {"wallet": wallet, "t": now, "rows": rows, "valueSol": f("balancesSol"), "unclaimedSol": f("unclaimedFeesSol"),
            "pnlSol": f("pnlSol"), "depositSol": f("totalDepositSol"), "exitsCfg": cfg["exits"],
            "walletSol": wallet_sol(wallet)}

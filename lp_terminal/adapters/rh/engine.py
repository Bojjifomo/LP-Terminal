"""Robinhood Chain engine: the pool table, a wallet's positions and its leftover tokens, each kept for a moment.

LP Terminal asks here, and so does the old RH page (`rh_terminal/web.py`)."""
from __future__ import annotations

import json
import os
import sys
import threading
import time
import urllib.parse
from datetime import datetime, timezone

from . import DATA, activity, chain, pools, portfolio

POOL_TTL = 30
PF_TTL = 30

_lock = threading.Lock()
_cache: dict = {}
STATE: dict = {"ix": None, "book": None}
CFG: dict = {}


def use(cfg: dict) -> None:
    """The settings every read below works with."""
    global CFG
    CFG = cfg


def boot(cfg: dict):
    """Start from these settings: the swap index and the pool table on top of it. The caller starts the index."""
    use(cfg)
    STATE["ix"] = make_index(cfg)
    STATE["book"] = pools.Book(STATE["ix"], cfg)
    return STATE["ix"]


def _now_iso() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def practice_mode() -> bool:
    return str(os.environ.get("RH_PRACTICE_MODE", "")).strip().lower() in ("1", "true", "yes", "on")


def append(name: str, row: dict) -> None:
    DATA.mkdir(exist_ok=True)
    with open(DATA / name, "a") as f:
        f.write(json.dumps(row, default=str) + "\n")


def notify(text: str) -> None:
    """Print, and send to Telegram when RH_TG_BOT_TOKEN + RH_TG_CHAT_ID (or DLMM's) are set."""
    print(text, flush=True)
    token = os.environ.get("RH_TG_BOT_TOKEN") or os.environ.get("DLMM_TG_BOT_TOKEN")
    chat = os.environ.get("RH_TG_CHAT_ID") or os.environ.get("DLMM_TG_CHAT_ID")
    if token and chat:
        try:
            body = urllib.parse.urlencode({"chat_id": chat, "text": text[:4000], "disable_web_page_preview": "true"}).encode()
            chain.urlopen(f"https://api.telegram.org/bot{token}/sendMessage", timeout=10, data=body).read()
        except Exception as exc:
            print(f"  (telegram failed: {exc})", file=sys.stderr)


def make_index(cfg: dict):
    return activity.Index(DATA, backfill_hours=float(cfg["scan"]["backfillHours"]), poll_sec=float(cfg["scan"]["pollSec"]))


# ------------------------------------------------------------- json files ----
def _jload(name: str, default):
    try:
        return json.loads((DATA / name).read_text())
    except (OSError, ValueError):
        return default


def _jsave(name: str, obj) -> None:
    DATA.mkdir(exist_ok=True)
    (DATA / name).write_text(json.dumps(obj, indent=1))


def watchlist() -> list[dict]:
    return _jload("watchlist.json", [])


def watch_set(pool: str, symbol: str, on: bool) -> list[dict]:
    cur = [w for w in watchlist() if w.get("pool") != pool]
    if on:
        cur.append({"pool": pool, "symbol": symbol, "addedAt": time.time()})
    _jsave("watchlist.json", cur)
    with _lock:
        _cache.pop("pools", None)
    return cur


# ------------------------------------------------------------------ pools ----
_build = threading.Lock()


def pool_rows(force: bool = False) -> dict:
    with _lock:
        hit = _cache.get("pools")
        if hit and not force and time.time() - hit["t"] < POOL_TTL:
            return hit["data"]
    with _build:                     # one build at a time; whoever waited gets the fresh one
        with _lock:
            hit = _cache.get("pools")
            if hit and time.time() - hit["t"] < 3:
                return hit["data"]
        data = STATE["book"].rows(watch=[w["pool"] for w in watchlist()])
        with _lock:
            _cache["pools"] = {"t": time.time(), "data": data}
    _ping_notify(data)
    return data


_ping_sent: dict = {}


_blast_at = {"t": 0.0}


def _fmt_usd(v) -> str:
    if v is None:
        return "?"
    return f"${v / 1e6:.2f}M" if v >= 1e6 else f"${v / 1e3:.1f}k" if v >= 1e3 else f"${v:.0f}"


def blast_text(data: dict) -> str | None:
    """DLMM-style top-N card: one block per PING pool, best first."""
    rows = {r["pool"]: r for r in data["rows"]}
    ping = [rows[x["pool"]] for x in data["ping"].get("rows") or [] if x["pool"] in rows]
    if not ping:
        return None
    out = [f"📡 RH TOP {len(ping)} USDG POOLS · {datetime.now():%H:%M}", f"filter: {data['ping'].get('filter', '')}", ""]
    for n, r in enumerate(ping, 1):
        c1 = (r.get("chg") or {}).get("1h")
        vm = r.get("volMcap24h")
        out += [f"{n}. {r['symbol']} · fee {r['lpFeePct']}% · {r['verdict']['level']}",
                f"   🧹 {r.get('feePace24h') or 0:.1f}%/hari · 💰 fee 1j {_fmt_usd(r['fees'].get('1h'))} · 📊 TVL {_fmt_usd(r['tvlUsd'])}",
                f"   📌 mcap {_fmt_usd(r['mcapUsd'])} · 🥩 vol/mcap {vm if vm is not None else '?'}x · ⏳ 1j {c1 if c1 is not None else '?'}% · ⏰ {r['ageHours'] or 0:.0f}j",
                f"   https://dexscreener.com/robinhood/{r['pool']}"]
    return "\n".join(out)


def _ping_notify(data: dict) -> None:
    """Telegram (if set). ping.mode new: once per pool per 6 hours when it newly enters PING.
    blast: the whole top N every ping.blastEveryMin minutes (DLMM's card)."""
    p = CFG.get("ping") or {}
    if p.get("mode") == "blast":
        if time.time() - _blast_at["t"] >= float(p.get("blastEveryMin") or 30) * 60:
            txt = blast_text(data)
            if txt:
                _blast_at["t"] = time.time()
                notify(txt)
        return
    rows = {r["pool"]: r for r in data["rows"]}
    for p in data["ping"].get("new") or []:
        if time.time() - _ping_sent.get(p, 0) < 6 * 3600 or p not in rows:
            continue
        _ping_sent[p] = time.time()
        r = rows[p]
        notify(f"📡 PING baru: {r['symbol']}/{r['quoteSymbol']} fee {r['lpFeePct']}% · TVL ${r['tvlUsd'] or 0:,.0f} · "
               f"fee 1 jam ${r['fees'].get('1h') or 0:,.0f} ({(r['feePctDay'].get('1h') or 0):.1f}%/hari)\n"
               f"https://dexscreener.com/robinhood/{p}")


# -------------------------------------------------------------- portfolio ----
def portfolio_of(wallet: str, force: bool = False) -> dict:
    key = ("pf", wallet.lower())
    with _lock:
        hit = _cache.get(key)
        if hit and not force and time.time() - hit["t"] < PF_TTL:
            return hit["data"]
    cfg = CFG
    pf = portfolio.portfolio(wallet, cfg, DATA, STATE["book"])
    with _lock:
        _cache[key] = {"t": time.time(), "data": pf}
    _seen_tokens([r["token"] for r in pf["rows"]], [r["pool"] for r in pf["rows"]])
    return pf


def _seen_tokens(tokens: list[str], pool_ids: list[str]) -> None:
    """Remember every token a ladder held (and its pool), so Cleanup can find leftovers later."""
    d = _jload("tokens_seen.json", {})
    for t, p in zip(tokens, pool_ids):
        d.setdefault(t, p)
    _jsave("tokens_seen.json", d)


# ---------------------------------------------------------------- cleanup ----
def cleanup_list(wallet: str) -> list[dict]:
    """Tokens this wallet's ladders have held, with a balance now, each with its deepest USDG/ETH pool."""
    seen = _jload("tokens_seen.json", {})
    toks = [t for t in seen if t not in (chain.USDG, chain.WETH, chain.ZERO)]
    if not toks:
        return []
    bals = chain.multicall([(t, chain.SEL["balanceOf"] + chain.addr_word(wallet)) for t in toks])
    book = STATE["book"]
    meta = book.tokens(toks)
    rows = (pool_rows().get("rows") or [])
    out = []
    for t, b in zip(toks, bals):
        raw = chain.to_int(chain.words(b)[0]) if b else 0
        if not raw:
            continue
        cands = [r for r in rows if r["token"] == t and r["tvlUsd"]]
        best = max(cands, key=lambda r: r["tvlUsd"]) if cands else None
        pool = best["pool"] if best else seen[t]
        px = best["priceUsd"] if best else None
        dec = (meta.get(t) or {}).get("decimals", 18)
        out.append({"token": t, "symbol": (meta.get(t) or {}).get("symbol"), "pool": pool,
                    "valueUsd": raw / 10 ** dec * px if px else 0})
    return out

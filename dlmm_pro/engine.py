"""DLMM Pro reads: pools, one wallet's positions, candles, the same coin on regular DLMM, and an
open simulation. Read-only: no private key is read here and nothing can be signed or sent.

Data:   https://dlmm-pro.datapi.meteora.ag  (regular DLMM twin: https://dlmm.datapi.meteora.ag)
Wallet: DLMM_PRO_WALLET only. It never falls back to SOLANA_WALLET.
"""
from __future__ import annotations

import json
import math
import os
import re
import subprocess
import threading
import time
import urllib.error
import urllib.parse
from pathlib import Path

from lp_terminal.adapters.base import http_json
from lp_terminal.core import filters, ta_range
from lp_terminal.core.paper_arena import num

ROOT = Path(__file__).resolve().parent
EXECUTOR = ROOT / "executor"
API = {"pro": "https://dlmm-pro.datapi.meteora.ag", "dlmm": "https://dlmm.datapi.meteora.ag"}
PUBLIC_RPC = "https://api.mainnet-beta.solana.com"
SOL = "So11111111111111111111111111111111111111112"
QUOTES = {SOL: "SOL", "EPjFWdd5AufqSSqeM2qN1xzybapC8G4wEGGkZwyTDt1v": "USDC", "Es9vMFrzaCERmJfrF4H2FYD4KCoNkY11McCe8BenwNYB": "USDT"}
WINDOWS = ("30m", "1h", "4h", "12h", "24h")
HOURS = {"30m": 0.5, "1h": 1, "4h": 4, "12h": 12, "24h": 24}
POOL_TTL, PF_TTL, TWIN_TTL = 60.0, 25.0, 300.0
B58 = re.compile(r"[1-9A-HJ-NP-Za-km-z]{32,44}")
SOLSCAN = "https://solscan.io/account/"


class ProError(ValueError):
    """A problem worth showing to the person as it is."""


def config() -> dict:
    return json.loads((ROOT / "config.json").read_text(encoding="utf-8"))


def address(text, what: str = "Alamat wallet") -> str:
    """A base58 address of exactly 32 bytes, or ProError. The bad input is never echoed: it could be a key."""
    s = str(text or "").strip()
    if B58.fullmatch(s):
        n = 0
        for c in s:
            n = n * 58 + "123456789ABCDEFGHJKLMNPQRSTUVWXYZabcdefghijkmnopqrstuvwxyz".index(c)
        if (len(s) - len(s.lstrip("1"))) + (n.bit_length() + 7) // 8 == 32:
            return s
    raise ProError(f"{what} Solana nggak valid.")


def wallet_from_env() -> str:
    raw = os.environ.get("DLMM_PRO_WALLET", "").strip()
    return address(raw, "DLMM_PRO_WALLET di .env: alamat") if raw else ""


def rpc_url() -> str:
    for name in ("DLMM_PRO_RPC_URL", "SOLANA_RPC_URL"):
        if os.environ.get(name, "").strip():
            return os.environ[name].strip()
    helius = os.environ.get("HELIUS_API_KEY", "").strip()
    return f"https://mainnet.helius-rpc.com/?api-key={helius}" if helius else PUBLIC_RPC


def fetch(venue: str, path: str, **params):
    if ta_range.offline():
        raise ProError("Mode offline: data DLMM Pro nggak diambil.")
    q = urllib.parse.urlencode({k: v for k, v in params.items() if v is not None})
    try:
        return http_json(f"{API[venue]}/{path}" + (f"?{q}" if q else ""), timeout=15)
    except urllib.error.HTTPError as exc:
        if exc.code == 429:
            raise ta_range.RateLimited() from exc
        raise


# ---------------------------------------------------------------- pools ----
def normalize(p: dict, now: float, venue: str = "pro") -> dict | None:
    """One API pool in the terminal's row shape, or None when it has no SOL / USDC / USDT side.
    Prices are per coin in the quote. `inverted` marks pools whose quote is token X."""
    x, y, c = p["token_x"], p["token_y"], p.get("pool_config") or {}
    if y["address"] in QUOTES:
        coin, quote, inverted = x, y, False
    elif x["address"] in QUOTES:
        coin, quote, inverted = y, x, True
    else:
        return None
    tvl = num(p.get("tvl"), 0.0)
    vol = {w: num((p.get("volume") or {}).get(w)) for w in WINDOWS}
    fees = {w: num((p.get("fees") or {}).get(w)) for w in WINDOWS}          # already without the protocol share
    price = num(p.get("current_price"))
    if inverted and price:
        price = 1 / price
    base, dynamic = num(c.get("base_fee_pct"), 0.0), num(p.get("dynamic_fee_pct"), 0.0)
    created = num(p.get("created_at"), 0) / 1000 or None
    quote_usd = num(quote.get("price")) or (None if quote["address"] == SOL else 1.0)
    f4, f24 = fees["4h"], fees["24h"]
    age = (now - created) / 3600 if created else None
    # Last 4h against the pool's own 24h average: 1 is steady, near 0 means the rush is over.
    pace = f4 / 4 / (f24 / min(24.0, max(age or 24.0, 4.0))) if f4 is not None and f24 else None
    return {"venue": venue, "pool": p["address"], "token": coin["address"], "symbol": str(coin.get("symbol") or "?")[:32],
            "quoteSymbol": QUOTES[quote["address"]], "quote": quote["address"], "quoteUsd": quote_usd, "inverted": inverted,
            "price": price, "priceUsd": num(coin.get("price")) or (price * quote_usd if price and quote_usd else None),
            "mcapUsd": num(coin.get("market_cap")) or None, "holders": coin.get("holders"), "tvlUsd": tvl,
            "lpFeePct": round(base + dynamic, 6), "baseFeePct": base, "dynamicFee": bool(c.get("dynamic_fee_initialized") or dynamic),
            "feeScheduler": bool(c.get("is_fee_scheduler_active")), "protocolCut": num(c.get("protocol_fee_pct"), 10.0) / 100,
            "tickSpacing": int(num(c.get("tick_spacing"), 0)), "binStep": int(num(c.get("bin_step"), 0)) or None,
            "ageHours": age, "createdAt": created, "vol": vol, "fees": fees,
            "feePctDay": {w: fees[w] / tvl * 100 * 24 / HOURS[w] if tvl > 0 and fees[w] is not None else None for w in WINDOWS},
            "pace4h": round(pace, 3) if pace is not None else None,
            "depositOpen": p.get("add_liquidity_enabled") is not False, "withdrawOpen": p.get("remove_liquidity_enabled") is not False,
            "freezable": coin.get("freeze_authority_disabled") is False, "verified": bool(coin.get("is_verified")),
            "url": SOLSCAN + p["address"]}


def judge(row: dict, cfg: dict, now: float) -> dict:
    """The terminal's own gate, plus what only this venue tells us."""
    v = filters.evaluate(row, cfg, now)
    closed = [t for t, bad in (("deposit ditutup di pool ini", not row["depositOpen"]), ("withdraw ditutup di pool ini", not row["withdrawOpen"])) if bad]
    flags = []
    if row["pace4h"] is not None and row["pace4h"] < cfg["fadingBelow"]:
        flags.append(f"fee meredup: 4 jam terakhir cuma {row['pace4h'] * 100:.0f}% dari rata-rata 24 jam")
    if row["feeScheduler"]:
        flags.append("fee masih turun otomatis (fee scheduler aktif)")
    if row["freezable"]:
        flags.append("token bisa dibekukan pembuatnya (freeze authority aktif)")
    v["gatesFailed"] = closed + v["gatesFailed"]
    v["flags"] = v["flags"] + flags
    v["reasons"] = [{"ok": False, "text": t} for t in closed] + v["reasons"] + [{"ok": False, "text": t, "flag": True} for t in flags]
    if closed:
        v["level"] = "SKIP"
    elif flags and v["level"] == "OPEN":
        v["level"] = "CAREFUL"
    return v


class Cache:
    """Last good answer per key. One request at a time per cache; a failed read serves the old one, marked."""

    def __init__(self, ttl: float, cap: int = 100):
        self.ttl, self.cap, self.data, self.lock = ttl, cap, {}, threading.Lock()

    def get(self, key, load, force: bool = False) -> dict:
        hit = self.data.get(key)
        if hit and not force and time.time() - hit["t"] < self.ttl:
            return hit
        with self.lock:
            hit = self.data.get(key)
            if hit and time.time() - hit["t"] < (3.0 if force else self.ttl):
                return hit
            try:
                fresh = {**load(), "t": time.time()}
            except Exception as exc:
                if not hit:
                    raise
                return {**hit, "stale": True, "error": reason(exc)}
            self.data[key] = fresh
            while len(self.data) > self.cap:
                self.data.pop(min(self.data, key=lambda k: self.data[k]["t"]))
            return fresh


def reason(exc: BaseException) -> str:
    if isinstance(exc, ProError):
        return str(exc)
    if isinstance(exc, ta_range.RateLimited):
        return "API Meteora lagi membatasi request. Coba lagi sebentar."
    if isinstance(exc, urllib.error.HTTPError):
        return f"API Meteora jawab error {exc.code}."
    if isinstance(exc, (urllib.error.URLError, TimeoutError, OSError)):
        return "API Meteora nggak kejangkau. Cek koneksi."
    return "Jawaban API Meteora nggak kebaca. DLMM Pro masih beta, formatnya mungkin berubah."


POOLS, PORTFOLIO, TWINS, HISTORY = Cache(POOL_TTL, 1), Cache(PF_TTL, 10), Cache(TWIN_TTL), Cache(TWIN_TTL)


def _load_pools() -> dict:
    cfg, now = config(), time.time()
    got = fetch("pro", "pools", page_size=500, sort_by="fee_24h:desc", filter_by=f"tvl>={cfg['listMinTvlUsd']} && is_blacklisted=false")
    rows = []
    for p in got["data"]:
        try:
            row = normalize(p, now)
        except (KeyError, TypeError):
            continue                                                       # one odd pool must not hide the others
        if row:
            row["verdict"] = judge(row, cfg, now)
            rows.append(row)
    if got["data"] and not rows:
        raise KeyError("no readable pool")
    stats = None
    try:
        s = fetch("pro", "stats/protocol_metrics")
        stats = {"tvlUsd": num(s.get("total_tvl")), "vol24hUsd": num(s.get("volume_24h")), "fee24hUsd": num(s.get("fee_24h")), "pools": s.get("total_pools")}
    except Exception:
        pass
    return {"rows": rows, "stats": stats, "minTvlUsd": cfg["listMinTvlUsd"], "gates": cfg["gates"]}


def pools(force: bool = False) -> dict:
    return POOLS.get("all", _load_pools, force)


def pool_row(pool: str) -> dict:
    pool = address(pool, "Alamat pool")
    row = next((r for r in pools()["rows"] if r["pool"] == pool), None)
    if row:
        return row
    row = normalize(fetch("pro", f"pools/{pool}"), time.time())
    if not row:
        raise ProError("Pool ini nggak punya sisi SOL, USDC, atau USDT.")
    return {**row, "verdict": judge(row, config(), time.time())}


def twin(row: dict) -> dict | None:
    """The biggest regular DLMM pool for the same coin and quote, or None."""
    def load():
        now, out = time.time(), []
        for p in fetch("dlmm", "pools", page_size=20, sort_by="tvl:desc", query=row["token"])["data"]:
            r = normalize(p, now, "dlmm")
            if r and r["token"] == row["token"] and r["quote"] == row["quote"] and r["tvlUsd"] >= 500 and not p.get("is_blacklisted"):
                out.append(r)
        return {"row": out[0] if out else None}
    return TWINS.get((row["token"], row["quote"]), load)["row"]


def fee_days(venue: str, pool: str, tvl: float | None) -> list[dict]:
    """Fees per finished UTC day, oldest first, at most 7."""
    def load():
        rows = fetch(venue, f"pools/{pool}/volume/history", timeframe="24h")["data"]
        return {"rows": [{"t": int(r["timestamp"]), "feesUsd": num(r.get("fees"), 0.0), "volUsd": num(r.get("volume"), 0.0)} for r in rows][-7:]}
    return HISTORY.get((venue, pool), load)["rows"]


def detail(pool: str) -> dict:
    row, notes = pool_row(pool), []
    out = {"ok": True, "row": row, "twin": None, "days": [], "twinDays": [], "notes": notes, "presets": config()["presets"]}
    try:
        out["days"] = fee_days("pro", row["pool"], row["tvlUsd"])
    except Exception as exc:
        notes.append("Riwayat fee: " + reason(exc))
    try:
        out["twin"] = twin(row)
        if out["twin"]:
            out["twinDays"] = fee_days("dlmm", out["twin"]["pool"], out["twin"]["tvlUsd"])
    except Exception as exc:
        notes.append("Pembanding DLMM biasa: " + reason(exc))
    return out


# ---------------------------------------------------------------- portfolio ----
def _usd(pair) -> float:
    return num(((pair or {}).get("total") or {}).get("usd"), 0.0)


def _position(p: dict, group: dict) -> dict:
    u = p.get("unrealized_pnl") or {}
    ranges = p.get("current_ranges") or []
    invert = group["inverted"]
    price = num((group.get("pool") or {}).get("pool_price"))
    here = 1 / price if invert and price else price

    def pct(v):
        v = num(v)
        if not v or not here:
            return None
        return round(((1 / v if invert else v) / here - 1) * 100, 2)
    edges = [x for r in ranges for x in (pct(r.get("min_price")), pct(r.get("max_price"))) if x is not None]
    fees = [num((u.get(k) or {}).get("usd"), 0.0) for k in ("unclaimed_fee_token_x", "unclaimed_fee_token_y")]
    return {"id": p["position_address"], "symbol": group["symbol"], "slices": len(ranges),
            "loPct": min(edges) if edges else None, "hiPct": max(edges) if edges else None, "inRange": p.get("out_of_range") is False,
            "openedAt": num(p.get("created_at")), "depositUsd": _usd(p.get("all_time_deposits")), "withdrawnUsd": _usd(p.get("all_time_withdrawals")),
            "valueUsd": num(u.get("balances")), "unclaimedUsd": sum(fees) if u else None, "claimedUsd": _usd(p.get("all_time_fees")),
            "pnlUsd": num(p.get("pnl_usd")), "pnlPct": num(p.get("pnl_pct_change")), "url": SOLSCAN + p["position_address"]}


def _load_portfolio(wallet: str) -> dict:
    known = {r["pool"]: r for r in pools()["rows"]}
    opened = fetch("pro", f"wallets/{wallet}/positions/pools", status="open", page_size=100)
    closed = fetch("pro", f"wallets/{wallet}/positions/pools", status="closed", page_size=100)
    rows, notes = [], []
    if opened["total"] > len(opened["data"]) or closed["total"] > len(closed["data"]):
        notes.append("Cuma 100 pool terakhir yang dihitung.")
    for g in opened["data"]:
        row = known.get(g["pool_address"])
        inverted = g["token_y"] not in QUOTES and g["token_x"] in QUOTES
        coin = g["token_x"] if inverted is False else g["token_y"]
        if not row:
            try:
                row = normalize(fetch("pro", f"pools/{g['pool_address']}"), time.time())
            except Exception:
                row = None
        symbol = f"{row['symbol']}/{row['quoteSymbol']}" if row else f"{coin[:4]}…{coin[-4:]}"
        got = fetch("pro", f"wallets/{wallet}/positions/pools/{g['pool_address']}", status="open", page_size=100)
        rows += [{**_position(p, {**g, "symbol": symbol, "inverted": inverted}), "pool": g["pool_address"]} for p in got["data"]]
    done = {"positions": sum(int(g.get("positions_closed") or 0) for g in closed["data"]), "pnlUsd": sum(num(g.get("pnl_usd"), 0.0) for g in closed["data"]),
            "feesUsd": sum(_usd(g.get("all_time_fees")) for g in closed["data"]), "depositUsd": sum(_usd(g.get("all_time_deposits")) for g in closed["data"])}
    unknown = sum(r["pnlUsd"] is None for r in rows)
    if unknown:
        notes.append(f"{unknown} posisi belum punya nilai terbaru dari API, jadi nggak ikut dijumlah.")
    rows.sort(key=lambda r: -(r["openedAt"] or 0))
    total = {k: sum(r[k] or 0.0 for r in rows) for k in ("valueUsd", "unclaimedUsd", "claimedUsd", "pnlUsd", "depositUsd")}
    return {"wallet": wallet, "rows": rows, "total": total, "closed": done, "notes": notes}


def portfolio(wallet: str, force: bool = False) -> dict:
    wallet = address(wallet)
    return PORTFOLIO.get(wallet, lambda: _load_portfolio(wallet), force)


# ---------------------------------------------------------------- candles ----
class Candles:
    """5-minute candles for both venues, kept in memory and extended instead of re-read.

    The API gives at most 100 candles per request, so the first read of a pool takes a few pages.
    Volume arrives in USD and leaves in quote units, which is what the arena expects.
    """
    PAGE, FIRST, KEEP = 96 * 300, 72 * 3600, 8 * 86400

    def __init__(self, read=fetch, clock=time.time):
        self.read, self.clock, self.meta, self.store, self.lock = read, clock, {}, {}, threading.Lock()

    def learn(self, facts: dict) -> None:
        if facts.get("pool") and facts.get("venue"):
            with self.lock:
                self.meta[facts["pool"]] = {k: facts.get(k) for k in ("venue", "inverted", "quoteUsd", "createdAt")}

    def __call__(self, chain: str, pool: str, token: str, tf: str) -> list[dict]:
        with self.lock:
            m = self.meta.get(pool)
            s = self.store.setdefault(pool, {"rows": {}, "upto": 0})
        if not m or not m.get("quoteUsd"):
            raise ProError("pool belum dikenal")
        now = int(self.clock())
        start = int(max(s["upto"] - 300, now - self.KEEP) if s["upto"] else max(now - self.FIRST, (m.get("createdAt") or 0))) // 300 * 300
        while True:
            end = min(start + self.PAGE, now)
            for c in self.read(m["venue"], f"pools/{pool}/ohlcv", timeframe="5m", start_time=start, end_time=end)["data"]:
                s["rows"][int(c["timestamp"])] = {"t": c["timestamp"], "o": c["open"], "h": c["high"], "l": c["low"], "c": c["close"],
                                                  "v": num(c.get("volume"), 0.0) / m["quoteUsd"]}
            s["upto"] = end
            if end == now:
                break
            start = end
        for t in [t for t in s["rows"] if t < now - self.KEEP]:
            del s["rows"][t]
        rows = ta_range.clean_candles(s["rows"].values())
        if m["inverted"]:
            rows = [{**c, "o": 1 / c["o"], "h": 1 / c["l"], "l": 1 / c["h"], "c": 1 / c["c"]} for c in rows]
        if tf == "5m":
            # The arena replays closed candles once. A half-finished one would be locked in as final.
            return [c for c in rows if c["t"] + 300 <= now]
        return ta_range.aggregate(rows, ta_range.TIMEFRAMES[tf][2])


# ---------------------------------------------------------------- open simulation ----
_SIM = threading.Lock()


def sim_env() -> dict:
    """Only what node needs. Private keys in .env never reach the simulator."""
    keep = {k: v for k, v in os.environ.items()
            if k in ("PATH", "HOME", "TMPDIR", "SYSTEMROOT", "NODE_EXTRA_CA_CERTS", "SSL_CERT_FILE") or k.upper() in ("HTTP_PROXY", "HTTPS_PROXY", "NO_PROXY")
            or k == "NODE_USE_ENV_PROXY"}
    return {**keep, "DLMM_PRO_SIM_RPC": rpc_url()}


def split(usd: float, top: float, bottom: float, n: int, quote_usd: float) -> list[dict]:
    """The ladder as percent below spot, equal money per slice, quote amounts as plain decimals."""
    step = (bottom - top) / n
    return [{"topPct": round(top + i * step, 6), "bottomPct": round(top + (i + 1) * step, 6), "quote": f"{usd / n / quote_usd:.6f}"} for i in range(n)]


def ladder(body: dict) -> dict:
    """The person's range, checked. Same meaning as the live ladder: percent below spot."""
    usd, top, bottom, n = num(body.get("usd")), num(body.get("top"), 0.0), num(body.get("bottom")), num(body.get("slices"), 5)
    if usd is None or not 1 <= usd <= 1_000_000:
        raise ProError("Modal harus antara $1 dan $1.000.000.")
    if bottom is None or not 0 <= top < bottom <= 95:
        raise ProError("Range harus: mulai 0 atau lebih, bottom lebih jauh, maksimal 95%.")
    if n is None or n != int(n) or not 1 <= n <= 10:
        raise ProError("Slice harus 1 sampai 10.")
    return {"usd": usd, "top": top, "bottom": bottom, "slices": int(n)}


def race_rules(body: dict) -> dict:
    """When a paper race ends by itself. Candles are 5 minutes, so shorter than 10 means nothing."""
    hold, stop = num(body.get("holdMinutes"), 10080.0), body.get("stopLossPct")
    if not 10 <= hold <= 10080:
        raise ProError("Maksimal tahan harus 10 menit sampai 7 hari (10080 menit).")
    if stop in (None, "", 0):
        return {"maxHoldHours": hold / 60, "stopLossPct": None}
    stop = num(stop)
    if stop is None or not 0.5 <= stop <= 95:
        raise ProError("Stop loss harus 0,5 sampai 95%, atau kosong buat mati.")
    return {"maxHoldHours": hold / 60, "stopLossPct": stop}


def simulate(wallet: str, pool: str, body: dict) -> dict:
    wallet, row, want = address(wallet), pool_row(pool), ladder(body)
    if ta_range.offline():
        raise ProError("Mode offline: simulasi nggak jalan.")
    if not row["quoteUsd"]:
        raise ProError("Harga quote nggak ketahuan, simulasi nggak bisa dihitung.")
    if not (EXECUTOR / "node_modules" / "@meteora-ag" / "dlmm-pro-sdk").is_dir():
        raise ProError("SDK DLMM Pro belum terpasang. Buka ulang app lewat file 'Buka LP Terminal', nanti kepasang sendiri.")
    job = {"wallet": wallet, "pool": row["pool"], "inverted": row["inverted"],
           "ranges": split(want["usd"], want["top"], want["bottom"], want["slices"], row["quoteUsd"])}
    if not _SIM.acquire(blocking=False):
        raise ProError("Masih ada simulasi yang jalan. Tunggu sebentar.")
    try:
        p = subprocess.run(["node", "simulate.mjs"], cwd=str(EXECUTOR), input=json.dumps(job), capture_output=True, text=True, timeout=60, env=sim_env())
        out = json.loads(p.stdout.strip().splitlines()[-1])
    except FileNotFoundError:
        raise ProError("Node.js belum terpasang.") from None
    except subprocess.TimeoutExpired:
        raise ProError("RPC Solana nggak jawab dalam 60 detik.") from None
    except (ValueError, IndexError):
        raise ProError("Simulator nggak ngasih jawaban yang kebaca.") from None
    finally:
        _SIM.release()
    if not out.get("ok"):
        raise ProError("Simulasi gagal jalan: " + str(out.get("error") or "tanpa keterangan")[:200])
    return {**out, "symbol": row["symbol"], "quoteSymbol": row["quoteSymbol"], **want}

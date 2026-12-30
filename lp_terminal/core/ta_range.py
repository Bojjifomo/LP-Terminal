"""Candles, technical range bounds and the 1..5 slice challengers.

Three parts, all stdlib:
  CandleFeed     cached OHLCV reads that never block a web request and back off on HTTP 429
  analyze        pure indicators -> regime, levels, [bottom, top] and a written reason
  build_ladders  pure bounds -> the five challengers, same total capital
  ladder_params  the ONLY translation from TA percent to a live ladder's top / bottom fields

Thresholds here are starting values, not calibrated on your trades.
"""
from __future__ import annotations

import math
import os
import threading
import time
import urllib.error
import urllib.parse

NETWORKS = {"elysium": "elysium", "rh": "robinhood", "solana": "solana", "bnb": "bsc", "ink": "ink", "xlayer": "x-layer"}
TIMEFRAMES = {"5m": ("minute", 5, 300), "15m": ("minute", 15, 900), "1h": ("hour", 1, 3600), "4h": ("hour", 4, 14400)}
TTL = {"5m": 300.0, "15m": 900.0, "1h": 900.0, "4h": 1800.0}
MIN_BARS_1H = 30


def offline() -> bool:
    return os.environ.get("LP_OFFLINE", "").strip().lower() in ("1", "true", "yes")


# ---------------------------------------------------------------- candles ----
class RateLimited(Exception):
    def __init__(self, retry_after: float | None = None):
        super().__init__("rate limited")
        self.retry_after = retry_after


def clean_candles(raw) -> list[dict]:
    """Sorted, unique, finite candles with a consistent high and low. Bad rows are dropped."""
    out = {}
    for c in raw or []:
        try:
            t, o, h, l, cl, v = (c["t"], c["o"], c["h"], c["l"], c["c"], c.get("v") or 0) if isinstance(c, dict) else c[:6]
            t, o, h, l, cl, v = int(t), float(o), float(h), float(l), float(cl), float(v or 0)
        except (TypeError, ValueError, KeyError):
            continue
        if not all(math.isfinite(x) for x in (o, h, l, cl, v)) or min(o, h, l, cl) <= 0 or v < 0:
            continue
        out[t] = {"t": t, "o": o, "h": max(o, h, l, cl), "l": min(o, h, l, cl), "c": cl, "v": v}
    return [out[t] for t in sorted(out)]


def fetch_gecko(chain: str, pool: str, token: str, tf: str) -> list[dict]:
    """One GeckoTerminal request. Asked for the token's own price in the pool's other token, so a
    pool whose base is the quote currency is not read upside down. Volume comes back in that other token
    too (checked against the USD series), so callers multiply it by the quote price."""
    from ..adapters.base import http_json
    unit, agg, _ = TIMEFRAMES[tf]
    q = {"aggregate": agg, "limit": 1000, "currency": "token"}
    if token:
        q["token"] = token
    url = (f"https://api.geckoterminal.com/api/v2/networks/{NETWORKS[chain]}/pools/"
           f"{urllib.parse.quote(pool, safe='')}/ohlcv/{unit}?{urllib.parse.urlencode(q)}")
    try:
        j = http_json(url, timeout=12)
    except urllib.error.HTTPError as exc:
        if exc.code == 429:
            try:
                after = float((exc.headers or {}).get("Retry-After") or 0) or None
            except (TypeError, ValueError):
                after = None
            raise RateLimited(after) from exc
        raise
    rows = (((j or {}).get("data") or {}).get("attributes") or {}).get("ohlcv_list")
    if rows is None:
        raise ValueError("no candles in reply")
    return clean_candles(rows)


class CandleFeed:
    """In-memory candle cache.

    get()    returns at once. Missing or old data starts one background read.
    fetch()  waits for the read; only the arena's own thread may call it.
    One read per (chain, pool, timeframe) at a time, spaced out, and none at all while the API
    says 429: that pause doubles from 1 to 30 minutes and is cleared by the next good read.
    """
    MAX_KEYS = 200

    def __init__(self, fetcher=None, clock=time.time, sleep=time.sleep, spacing: float = 6.0):
        self._fetcher, self._clock, self._sleep, self._spacing = fetcher, clock, sleep, spacing
        self._lock = threading.Lock()
        self._gate = threading.Lock()            # serialises requests to the API
        self._data: dict[tuple, dict] = {}
        self._flight: dict[tuple, threading.Event] = {}
        self._pause_until = 0.0
        self._strikes = 0
        self._last_call = 0.0

    @property
    def enabled(self) -> bool:
        return self._fetcher is not None or not offline()

    def _view(self, key) -> dict:
        now, hit = self._clock(), self._data.get(key) or {}
        rows, t = hit.get("rows"), hit.get("t")
        paused = max(0.0, self._pause_until - now)
        if rows is not None:
            fresh = now - t < TTL[key[3]]
            return {"status": "ok" if rows else "empty", "candles": rows, "t": t, "stale": not fresh, "retryIn": paused}
        if not self.enabled:
            return {"status": "offline", "candles": [], "t": None, "stale": True, "retryIn": 0}
        if paused:
            return {"status": "rate_limited", "candles": [], "t": None, "stale": True, "retryIn": round(paused)}
        if hit.get("retryAt", 0) > now:
            return {"status": "error", "candles": [], "t": None, "stale": True, "retryIn": round(hit["retryAt"] - now)}
        return {"status": "loading", "candles": [], "t": None, "stale": True, "retryIn": 2}

    def _due(self, key) -> bool:
        now, hit = self._clock(), self._data.get(key) or {}
        return (self.enabled and now >= self._pause_until and now >= hit.get("retryAt", 0)
                and (hit.get("rows") is None or now - hit["t"] >= TTL[key[3]]))

    def _claim(self, key) -> tuple[threading.Event, bool]:
        """(event, True) for the one caller that must do the read."""
        ev = self._flight.get(key)
        if ev:
            return ev, False
        ev = self._flight[key] = threading.Event()
        return ev, True

    def _read(self, key, ev) -> None:
        chain, pool, token, tf = key
        try:
            with self._gate:
                wait = self._last_call + self._spacing - self._clock()
                if wait > 0:
                    self._sleep(min(wait, self._spacing))
                if self._clock() < self._pause_until:       # another read was refused meanwhile
                    return
                self._last_call = self._clock()
                rows = clean_candles((self._fetcher or fetch_gecko)(chain, pool, token, tf))
            with self._lock:
                self._strikes = 0
                self._data[key] = {"rows": rows, "t": self._clock(), "fails": 0}
                while len(self._data) > self.MAX_KEYS:
                    self._data.pop(min(self._data, key=lambda k: self._data[k].get("t") or 0))
        except RateLimited as exc:
            with self._lock:
                self._strikes += 1
                pause = max(min(1800.0, 60.0 * 2 ** (self._strikes - 1)), min(3600.0, exc.retry_after or 0))
                self._pause_until = self._clock() + pause
        except Exception:
            with self._lock:
                hit = self._data.setdefault(key, {})
                hit["fails"] = hit.get("fails", 0) + 1
                hit["retryAt"] = self._clock() + min(1800.0, 60.0 * 2 ** (hit["fails"] - 1))
        finally:
            with self._lock:
                self._flight.pop(key, None)
            ev.set()

    @staticmethod
    def _key(chain, pool, token, tf):
        if chain not in NETWORKS or tf not in TIMEFRAMES:
            raise ValueError("unknown chain or timeframe")
        if chain != "solana":
            pool, token = str(pool).lower(), str(token or "").lower()
        return chain, str(pool), str(token or ""), tf

    def get(self, chain: str, pool: str, token: str, tf: str) -> dict:
        key = self._key(chain, pool, token, tf)
        with self._lock:
            start = False
            if self._due(key):
                ev, start = self._claim(key)
            view = self._view(key)
        if start:
            threading.Thread(target=self._read, args=(key, ev), daemon=True, name=f"candles-{chain}-{tf}").start()
        return view

    def fetch(self, chain: str, pool: str, token: str, tf: str, timeout: float = 45.0) -> dict:
        key = self._key(chain, pool, token, tf)
        with self._lock:
            ev, mine = self._claim(key) if self._due(key) else (self._flight.get(key), False)
        if mine:
            self._read(key, ev)
        elif ev:
            ev.wait(timeout)
        with self._lock:
            return self._view(key)


# ---------------------------------------------------------------- indicators ----
def aggregate(candles: list[dict], sec: int) -> list[dict]:
    out: list[dict] = []
    for c in candles:
        t = c["t"] // sec * sec
        if out and out[-1]["t"] == t:
            b = out[-1]
            b["h"], b["l"], b["c"], b["v"] = max(b["h"], c["h"]), min(b["l"], c["l"]), c["c"], b["v"] + c["v"]
        else:
            out.append({**c, "t": t})
    return out


def atr(candles: list[dict], n: int = 14) -> float | None:
    """Wilder ATR in price units."""
    if len(candles) < n + 1:
        return None
    tr = [max(c["h"] - c["l"], abs(c["h"] - p["c"]), abs(c["l"] - p["c"])) for p, c in zip(candles, candles[1:])]
    a = sum(tr[:n]) / n
    for x in tr[n:]:
        a = ((n - 1) * a + x) / n
    return a


def ema(values: list[float], n: int) -> float | None:
    if len(values) < n:
        return None
    e = sum(values[:n]) / n
    for v in values[n:]:
        e += (v - e) * 2 / (n + 1)
    return e


def vwap(candles: list[dict]) -> float | None:
    vol = sum(c["v"] for c in candles)
    return sum((c["h"] + c["l"] + c["c"]) / 3 * c["v"] for c in candles) / vol if vol > 0 else None


def sigma(candles: list[dict]) -> float | None:
    r = [math.log(b["c"] / a["c"]) for a, b in zip(candles, candles[1:])]
    if len(r) < 2:
        return None
    m = sum(r) / len(r)
    return math.sqrt(sum((x - m) ** 2 for x in r) / (len(r) - 1))


def pivots(candles: list[dict], side: int = 2) -> dict:
    """Confirmed fractals only: a pivot needs `side` closed bars after it, so it never repaints."""
    lows, highs = [], []
    for i in range(side, len(candles) - side):
        around = [candles[j] for j in range(i - side, i + side + 1) if j != i]
        if all(candles[i]["l"] < x["l"] for x in around):
            lows.append(candles[i]["l"])
        if all(candles[i]["h"] > x["h"] for x in around):
            highs.append(candles[i]["h"])
    return {"lows": lows, "highs": highs}


def regime_of(atr_pct: float, ratio: float | None, stretch: float | None) -> str:
    r = ratio if ratio is not None else 1.0
    if r >= 2.5 and (stretch or 0) >= 3:
        return "BLOWOFF"
    if atr_pct >= 6 or r >= 1.5:
        return "VOLATILE"
    if atr_pct <= 2 and r <= 0.8:
        return "CALM"
    return "NORMAL"


def bounds(atr_pct: float, support_pct: float | None, resist_pct: float | None, regime: str) -> tuple[float, float]:
    """(bottomPct < 0, topPct >= 0), both signed percent from spot."""
    A = max(0.2, atr_pct)
    down = support_pct if support_pct is not None else 3 * A
    bottom = min(90.0, max(1.5 * A, min(6 * A, down + 0.15 * A)))
    top = 0.0 if regime == "BLOWOFF" else min(1.6 * A, resist_pct if resist_pct is not None else 1.6 * A, 90.0)
    return -round(bottom, 2), round(max(0.0, top), 2)


def analyze(candles_15m: list[dict], now: float | None = None) -> dict:
    """Range bounds from 15m candles; 1h and 4h bars are built from the same series. Only closed
    bars feed the indicators. The last close, closed bar or not, is the spot price."""
    c15 = clean_candles(candles_15m)
    if len(c15) < 20:
        return {"ok": False, "error": "Candle belum cukup buat analisa teknikal (butuh minimal 5 jam)."}
    now = now if now is not None else c15[-1]["t"] + 900
    spot = c15[-1]["c"]
    closed = [c for c in c15 if c["t"] + 900 <= now] or c15
    h1 = [c for c in aggregate(closed, 3600) if c["t"] + 3600 <= now]
    h4 = [c for c in aggregate(closed, 14400) if c["t"] + 14400 <= now]
    low_conf = len(h1) < MIN_BARS_1H
    base = h1 if len(h1) >= 15 else closed
    a = atr(base) or (sum(c["h"] - c["l"] for c in base) / len(base))
    if base is closed:
        a *= 2                                   # 15m ATR to an hourly scale (square root of 4)
    A = max(0.2, a / spot * 100)
    s24, s7 = sigma(h1[-25:]) if len(h1) >= 25 else None, sigma(h1[-169:]) if len(h1) >= 72 else None
    ratio = s24 / s7 if s24 is not None and s7 else None
    e20 = ema([c["c"] for c in h1], 20)
    vw = vwap([c for c in closed if c["t"] >= now - 86400])
    stretch = (spot - e20) / a if e20 and a else None
    reg = regime_of(A, ratio, stretch)
    sup = res = None
    sup_src = res_src = "3×ATR"
    if not low_conf:
        pv, gap = pivots(h1), 0.5 * a
        lows, highs = [x for x in pv["lows"] if x < spot - gap], [x for x in pv["highs"] if x > spot + gap]
        dc = h1[-20:]
        d_lo, d_hi = min(c["l"] for c in dc), max(c["h"] for c in dc)
        if lows:
            sup, sup_src = max(lows), "swing low"
        elif d_lo < spot - gap:
            sup, sup_src = d_lo, "Donchian 20"
        if highs:
            res, res_src = min(highs), "swing high"
        elif d_hi > spot + gap:
            res, res_src = d_hi, "Donchian 20"
    pct = lambda x: None if x is None else round((x / spot - 1) * 100, 2)  # noqa: E731
    sp, rp = pct(sup), pct(res)
    bottom, top = bounds(A, -sp if sp is not None else None, rp, reg)
    parts = [f"Support {sup_src} {sp:+.1f}%" if sp is not None else "Support belum kebentuk (pakai 3×ATR)",
             f"ATR(14) 1j {A:.1f}%"]
    if vw:
        parts.append(f"VWAP {pct(vw):+.1f}%")
    if rp is not None:
        parts.append(f"resistance {res_src} {rp:+.1f}%")
    shape = "bid-weighted" if -bottom > top * 1.25 else "seimbang"
    why = f"{', '.join(parts)} → range {shape} [{bottom:.1f}%, +{top:.1f}%]."
    if reg == "BLOWOFF":
        why += " BLOWOFF: sisi atas dimatikan, jangan beli token di puncak."
    if low_conf:
        why += f" Keyakinan rendah: baru {len(h1)} candle 1 jam."
    return {"ok": True, "spot": spot, "regime": reg, "atrPct": round(A, 2), "volRatio": round(ratio, 2) if ratio else None,
            "sigmaHour": s24 or s7 or A / 100 / 1.6, "supportPct": sp, "supportSource": sup_src if sp is not None else None,
            "resistancePct": rp, "resistanceSource": res_src if rp is not None else None,
            "vwapPct": pct(vw), "ema20Pct": pct(e20), "ema20h4Pct": pct(ema([c["c"] for c in h4], 20)),
            "bottomPct": bottom, "topPct": top, "confidence": "low" if low_conf else "normal",
            "bars1h": len(h1), "rationale": why, "asOf": c15[-1]["t"]}


# ---------------------------------------------------------------- challengers ----
def grid_ratio(tick_spacing=None, bin_step=None, fee_pct=None) -> float:
    """Price ratio of one step of the pool's range grid."""
    if bin_step:
        return 1 + float(bin_step) / 10_000
    sp = abs(int(tick_spacing or 0)) or {0.01: 1, 0.05: 10, 0.25: 50, 0.3: 60, 1.0: 200}.get(round(float(fee_pct or 0), 2), 60)
    return 1.0001 ** sp


def make_slices(edges: list[float], weights: list[float], usd: float, grid: float, bin_step=None) -> list[dict]:
    """Stacked slices from descending signed-percent edges, snapped to the grid with entry on a grid
    line. Every slice keeps at least one step and the dollars always add up to `usd`."""
    k = [round(math.log(max(0.02, 1 + e / 100)) / math.log(grid)) for e in edges]
    for i in range(1, len(k)):
        k[i] = min(k[i], k[i - 1] - 1)
    total = sum(weights)
    return [{"lo": grid ** k[i + 1], "hi": grid ** k[i], "usd": usd * w / total, **({"binStep": bin_step} if bin_step else {})}
            for i, w in enumerate(weights)]


def build_ladders(ta: dict, usd: float, *, grid: float, bin_step=None) -> list[dict]:
    """The five challengers. Same dollars, different range and split."""
    A, B, T = max(0.2, ta["atrPct"]), -ta["bottomPct"], ta["topPct"]
    ct, cb = min(T, 0.75 * A), min(B, 1.5 * A)
    if B - cb < 0.25 * A:                       # keep room for the slices under the core
        cb = 0.6 * B
    mid = (cb + B) / 2
    wide_b, wide_t = min(90.0, max(B, 4 * A)), 0.0 if ta["regime"] == "BLOWOFF" else max(T, 2 * A)
    even = lambda top, bottom, n: [top - (top + bottom) * i / n for i in range(n + 1)]  # noqa: E731
    plans = [("s1", "1-Slice TA", [ct, -cb], [1]),
             ("s2", "2-Slice TA", [ct, -cb, -B], [60, 40]),
             ("s3", "3-Slice TA", [ct, -cb, -mid, -B], [45, 30, 25]),
             ("s4", "4-Slice TA", even(T, B, 4), [15, 20, 30, 35]),
             ("s5", "5-Slice TA", even(wide_t, wide_b, 5), [20] * 5)]
    return [{"id": i, "name": n, "slices": make_slices(e, w, usd, grid, bin_step)} for i, n, e, w in plans]


def ladder_slices(top_down_pct: float, bottom_pct: float, n: int, usd: float, *, grid: float, bin_step=None) -> list[dict]:
    """The terminal's own ladder: n equal bands from `top_down_pct` to `bottom_pct` BELOW spot,
    filled 1:2:..:n toward the bottom (same shape as the live planners)."""
    n = max(1, min(12, int(n)))
    top, bot = max(0.0, float(top_down_pct)), min(98.0, abs(float(bottom_pct)))
    if bot <= top:
        raise ValueError("bottom harus lebih dalam dari mulai")
    a, b = math.log(1 - top / 100), math.log(1 - bot / 100)
    edges = [(math.exp(a + (b - a) * i / n) - 1) * 100 for i in range(n + 1)]
    return make_slices(edges, list(range(1, n + 1)), usd, grid, bin_step)


def openable(slices: list[dict]) -> str:
    """'ladder' when the live opener can place it (quote only, nothing above spot), else 'paper-only'."""
    return "ladder" if all(s["hi"] <= 1 + 1e-9 for s in slices) else "paper-only"


def envelope(slices: list[dict]) -> tuple[float, float]:
    return (min(s["lo"] for s in slices) - 1) * 100, (max(s["hi"] for s in slices) - 1) * 100


def ladder_params(chain: str, bottom_pct: float, top_pct: float, slices: int = 3) -> dict:
    """Signed TA percent -> the live ladder form, bid side only.

    Elysium, RH, Solana, Ink and X Layer read `top` as "start this far BELOW spot": a positive number moves the
    ladder down. BNB reads `top` as a signed percent FROM spot: below spot is negative there. An
    upside TA value is therefore never passed on: the ladder starts at spot (0) on every chain.
    """
    if chain not in NETWORKS:
        raise ValueError("unknown chain")
    b, t = float(bottom_pct), float(top_pct)
    if not (math.isfinite(b) and math.isfinite(t)):
        raise ValueError("range must be finite")
    if b >= 0:
        raise ValueError("range TA nggak punya sisi di bawah harga, jadi ladder nggak bisa dipasang")
    if t <= b:
        raise ValueError("top harus di atas bottom")
    start = max(0.0, -t)                         # distance below spot, 0 when the top is above it
    bottom = round(min(98.0, max(1.0, -b)), 2)
    start = round(start, 2)
    if start >= bottom:
        raise ValueError("range terlalu sempit buat ladder")
    top = 0.0 if start == 0 else (-start if chain == "bnb" else start)
    return {"top": top, "bottom": bottom, "slices": max(1, min(5, int(slices))),
            "upsideDropped": t > 0, "upsidePct": round(t, 2) if t > 0 else 0.0}

"""How far this coin really fell in past 24-hour windows, turned into ladder bottoms (stdlib only).

  hourly      closed 1h candles -> one bar per hour, quiet hours filled flat
  measure     bars -> today's volatility against its own history, and three measured bottoms
  stay_pct    share of days a given bottom would have held
  ladder_loss what a 1:2:..:n ladder is down when price sits on its bottom, before fees

A bottom is the mean of two readings of the same history: the plain quantile of past 24h drops, and
that quantile rescaled to today's volatility. Checked on 2026-12-24 against 2,399 later days from 76
pools (at least 9 days old, so dead coins are under-represented): targets of 50 / 80 / 95% held
55.5 / 84.5 / 96.0% of the time, and 58 / 86 / 97% on days that started volatile.
"""
from __future__ import annotations

import math
import statistics

WINDOW = 24
MIN_HOURS = 72
SOLID_HOURS = 168
TARGETS = ((50, "Tipis"), (80, "Sedang"), (95, "Lebar"))
CHECK = {"pools": 76, "tests": 2399, "asOf": "2026-12-24", "held": {"50": 55.5, "80": 84.5, "95": 96.0}}


def hourly(candles: list[dict], now: float) -> list[tuple[float, float, float]]:
    """(high, low, close) for every hour. The API leaves out hours without a trade."""
    by = {int(c["t"]) // 3600: c for c in candles if c["t"] + 3600 <= now}
    if not by:
        return []
    out, last = [], None
    for hour in range(min(by), int(now) // 3600):
        c = by.get(hour)
        if c:
            last = c["c"]
            out.append((c["h"], c["l"], c["c"]))
        else:
            out.append((last, last, last))
    return out[-1000:]


def quantile(ordered: list[float], p: float) -> float:
    k = (len(ordered) - 1) * p
    i = int(k)
    return ordered[i] + (ordered[min(i + 1, len(ordered) - 1)] - ordered[i]) * (k - i)


def _history(bars) -> dict:
    n, vols, total = len(bars), [], 0.0
    size = [(h - l) / c for h, l, c in bars]
    for i in range(n):
        total += size[i] - (size[i - WINDOW] if i >= WINDOW else 0.0)
        vols.append(max(total / WINDOW, 1e-5) if i >= WINDOW - 1 else None)
    starts = range(WINDOW - 1, n - WINDOW)
    drops = [max(0.0, 1 - min(b[1] for b in bars[i + 1:i + WINDOW + 1]) / bars[i][2]) * 100 for i in starts]
    seen = [vols[i] for i in starts]
    return {"now": vols[-1], "vols": seen, "drops": sorted(drops), "ratios": sorted(d / v for d, v in zip(drops, seen))}


def _bottom(hist: dict, p: float) -> float:
    return (quantile(hist["drops"], p) + min(95.0, quantile(hist["ratios"], p) * hist["now"])) / 2


def stay_pct(hist: dict, bottom_pct: float) -> int:
    """Largest share of past days whose drop fits inside this bottom; never claims 100%."""
    lo, hi = 0.0, 1.0
    if _bottom(hist, 0.0) > bottom_pct:
        return 0
    for _ in range(24):
        mid = (lo + hi) / 2
        lo, hi = (mid, hi) if _bottom(hist, mid) <= bottom_pct else (lo, mid)
    return min(99, int(lo * 100 + 1e-6))


def ladder_loss(top_pct: float, bottom_pct: float, slices: int) -> float | None:
    """Percent lost on the deposit with price at the bottom. Slice k of n holds k parts of the money."""
    top, bottom, n = abs(top_pct), abs(bottom_pct), int(slices)
    if not (top < bottom < 100 and 1 <= n <= 50):
        return None
    end, step, kept = 1 - bottom / 100, (bottom - top) / n, 0.0
    for k in range(1, n + 1):
        a, b = 1 - (top + step * (k - 1)) / 100, 1 - (top + step * k) / 100
        kept += k * end / math.sqrt(a * b)       # a filled range buys at the geometric mean price
    return round((1 - kept / (n * (n + 1) / 2)) * 100, 1)


def measure(candles: list[dict], now: float, bottom_pct: float | None = None, peers: list[float] | None = None,
            change_24h: float | None = None) -> dict:
    bars = hourly(candles, now)
    if len(bars) < MIN_HOURS:
        return {"ok": False, "error": f"Baru ada {len(bars)} jam data harga, butuh minimal {MIN_HOURS} jam buat dibandingin."}
    hist = _history(bars)
    rank = round(100 * sum(v <= hist["now"] for v in hist["vols"]) / len(hist["vols"]))
    typical = statistics.median(hist["vols"])
    out = {
        "ok": True, "hours": len(bars), "days": round(len(bars) / 24, 1), "thin": len(bars) < SOLID_HOURS,
        "state": "LIAR" if rank >= 80 else "TENANG" if rank < 33 else "NORMAL",
        "rank": rank, "volRatio": round(hist["now"] / typical, 2),
        "ranges": [{"stay": p, "label": label, "bottom": min(95.0, max(1.0, math.ceil(_bottom(hist, p / 100) * 10) / 10))}
                   for p, label in TARGETS],
        "worst": round(hist["drops"][-1], 1), "check": CHECK,
    }
    if bottom_pct is not None:
        out["yours"] = {"bottom": bottom_pct, "stay": stay_pct(hist, bottom_pct)}
    moves = [abs(x) for x in peers or []]
    if len(moves) >= 10 and change_24h is not None:
        out["peers"] = {"n": len(moves), "median": round(statistics.median(moves), 1), "mine": round(abs(change_24h), 1)}
    return out

"""Concentrated-liquidity accounting and the pre-trade payoff simulator (pure, stdlib only).

This is the one place that knows what an LP position is worth. The Paper Arena, the payoff
curve and the sample previews all use it, so they cannot disagree.

Units: prices are ratios to the entry price (1.0 = entry), so any candle source works. Money is
USD at the entry quote price. For SOL/HYPE/ETH-quoted pools this means PnL is measured in the
quote token; a move in the quote token itself is not LP performance and is left out.

A slice is {"lo", "hi", "usd"}: a price band (ratios) and the dollars put into it.
"""
from __future__ import annotations

import math

FEE_HAIRCUT = 0.8            # part of the modelled fee share that is counted
MIN_IMPACT_PCT = 0.4         # same floor the Close + Swap confirmation already shows
DEFAULT_PROTOCOL_CUT = {"elysium": 0.10, "rh": 0.10, "solana": 0.10, "bnb": 0.33, "ink": 0.05, "xlayer": 0.25}

# ASSUMED network costs. The repo has no measured gas history, so these are editable defaults,
# never presented as measurements. Units x gwei x native price; Solana is native per transaction.
GAS_ASSUMED = {
    "elysium": {"gwei": 1.0, "nativeUsd": 40.0},
    "rh": {"gwei": 0.1, "nativeUsd": 3000.0},
    "bnb": {"gwei": 0.1, "nativeUsd": 600.0},
    "ink": {"gwei": 0.01, "nativeUsd": 1500.0},
    "xlayer": {"gwei": 0.07, "nativeUsd": 90.0},
    "solana": {"nativePerTx": 0.00006, "nativeUsd": 150.0},
}
GAS_UNITS = {"openBase": 150_000, "openSlice": 320_000, "closeBase": 100_000, "closeSlice": 220_000, "swap": 220_000}
SOL_RENT_PER_SLICE = 0.057   # refundable position rent: locked capital, not a cost


# ---------------------------------------------------------------- geometry ----
def is_dlmm(slice_: dict) -> bool:
    return bool(slice_.get("binStep"))


def _clamp(v: float, lo: float, hi: float) -> float:
    return max(lo, min(hi, v))


def _bins(s: dict) -> tuple[float, int, int]:
    """(ratio per bin, first bin, one past last bin). Bin k has price step**k; the entry price is bin 0."""
    step = 1.0 + float(s["binStep"]) / 10_000.0
    a = round(math.log(s["lo"]) / math.log(step))
    b = round(math.log(s["hi"]) / math.log(step))
    return step, a, max(b, a + 1)


def _geo(step: float, a: int, b: int) -> float:
    """Sum of step**k for a <= k < b."""
    return 0.0 if b <= a else (step ** b - step ** a) / (step - 1.0)


def _unit(s: dict) -> float:
    """V3 value at entry of one unit of liquidity."""
    a, b = s["lo"], s["hi"]
    p = _clamp(1.0, a, b)
    sp, sa, sb = math.sqrt(p), math.sqrt(a), math.sqrt(b)
    return (sp - sa) + (1 / sp - 1 / sb)


def liquidity(s: dict) -> float:
    return s["usd"] / _unit(s)


def holdings(s: dict, price: float) -> tuple[float, float]:
    """(quote USD, tokens) held by one slice at `price`. A token is worth `price`."""
    if price <= 0 or not math.isfinite(price):
        raise ValueError("price must be positive")
    if is_dlmm(s):
        step, a, b = _bins(s)
        each = s["usd"] / (b - a)                    # Spot shape: equal entry value per bin
        cut = math.floor(math.log(price) / math.log(step) + 1e-9) + 1   # bins below `cut` hold quote
        zero = _clamp(0, a, b)                       # bins below entry were funded with quote
        c = int(_clamp(cut, a, b))
        # quote-funded bins [a, zero): dollars above their price, each/p_k tokens below it
        quote = each * max(0, min(c, zero) - a)
        tokens = each * sum_inv(step, max(c, a), zero)
        # token-funded bins [zero, b): each tokens; sold for each*p_k once price reaches p_k
        if b > zero:
            sold = max(c, zero)
            quote += each * _geo(step, zero, sold)
            tokens += each * (b - sold)
        return quote, tokens
    a, b = s["lo"], s["hi"]
    p = _clamp(price, a, b)
    sp, sa, sb = math.sqrt(p), math.sqrt(a), math.sqrt(b)
    L = liquidity(s)
    return L * (sp - sa), L * (1 / sp - 1 / sb)


def sum_inv(step: float, a: int, b: int) -> float:
    """Sum of step**-k for a <= k < b."""
    return 0.0 if b <= a else (step ** -(a - 1) - step ** -(b - 1)) / (step - 1.0)


def value(slices: list[dict], price: float) -> float:
    return sum(q + t * price for q, t in (holdings(s, price) for s in slices))


def hodl(slices: list[dict], price: float) -> float:
    """The entry inventory, never deposited."""
    return sum(q + t * price for q, t in (holdings(s, 1.0) for s in slices))


def token_usd(slices: list[dict], price: float) -> float:
    return sum(holdings(s, price)[1] for s in slices) * price


# ---------------------------------------------------------------- costs ----
def swap_cost(usd: float, fee_pct: float, tvl_usd: float | None) -> float:
    """Pool fee plus price impact on the part that is swapped. Impact never drops below the floor."""
    if usd <= 1e-9:
        return 0.0
    impact = MIN_IMPACT_PCT
    if tvl_usd and tvl_usd > 0:
        impact = max(impact, usd / tvl_usd * 100.0)      # x*y=k, half the TVL on each side
    return usd * min(100.0, max(0.0, fee_pct) + impact) / 100.0


def gas_table(chain: str, native_usd: float | None = None, override: dict | None = None) -> dict:
    """USD per component. `override` (typed in by the user) wins, per component."""
    g = GAS_ASSUMED.get(chain) or GAS_ASSUMED["elysium"]
    px = native_usd if native_usd and native_usd > 0 else g["nativeUsd"]
    if chain == "solana":
        tx = g["nativePerTx"] * px
        out = {"openBase": 0.0, "openSlice": 2 * tx, "closeBase": 0.0, "closeSlice": tx, "swap": tx}
    else:
        out = {k: u * g["gwei"] * 1e-9 * px for k, u in GAS_UNITS.items()}
    src = "assumed"
    for k, v in (override or {}).items():
        if k in out and isinstance(v, (int, float)) and math.isfinite(v) and v >= 0:
            out[k], src = float(v), "yours"
    return {**out, "source": src, "rentLockedPerSlice": SOL_RENT_PER_SLICE * px if chain == "solana" else 0.0}


def open_gas(n: int, gas: dict, swapped: bool) -> float:
    return gas["openBase"] + n * gas["openSlice"] + (gas["swap"] if swapped else 0.0)


def close_gas(n: int, gas: dict, swapped: bool) -> float:
    return gas["closeBase"] + n * gas["closeSlice"] + (gas["swap"] if swapped else 0.0)


# ---------------------------------------------------------------- fees ----
def overlap(s: dict, low: float, high: float) -> float:
    """Part of a price move [low, high] (log distance) spent inside the slice. A flat price is in or out."""
    a, b = s["lo"], s["hi"]
    if high <= low * (1 + 1e-12):
        return 1.0 if a <= low < b else 0.0
    top, bot = min(b, high), max(a, low)
    return max(0.0, math.log(top / bot) / math.log(high / low)) if top > bot else 0.0


def density(s: dict) -> float:
    """Active liquidity of a slice: V3 liquidity, or dollars per bin on DLMM."""
    if is_dlmm(s):
        _, a, b = _bins(s)
        return s["usd"] / (b - a)
    return liquidity(s)


def pool_density(tvl_usd: float | None, core: dict, onchain: float | None = None) -> float | None:
    """Liquidity competing with you: all TVL packed into the narrow core band, or the real active
    liquidity when it is known and larger. Both choices make your share smaller."""
    guess = density({**core, "usd": tvl_usd}) if tvl_usd and tvl_usd > 0 else None
    known = [x for x in (guess, onchain) if x and x > 0 and math.isfinite(x)]
    return max(known) if known else None


def fee_income(slices: list[dict], low: float, high: float, vol_usd: float, *, fee_pct: float,
               protocol_cut: float, pool_liq: float | None, tvl_usd: float | None) -> float:
    """Fees for one stretch of real volume. Out of range earns nothing; the total share can never
    exceed the plain TVL share. Unknown pool liquidity earns nothing instead of a guess."""
    if not pool_liq or pool_liq <= 0 or vol_usd <= 0 or not tvl_usd or tvl_usd <= 0:
        return 0.0
    share = 0.0
    for s in slices:
        inside = overlap(s, low, high)
        if inside > 0:
            d = density(s)
            share += inside * d / (pool_liq + d)
    capital = sum(s["usd"] for s in slices)
    share = min(share, capital / (capital + tvl_usd))
    return vol_usd * max(0.0, fee_pct) / 100.0 * (1.0 - _clamp(protocol_cut, 0.0, 1.0)) * share * FEE_HAIRCUT


def time_in_range(slices: list[dict], low: float, high: float) -> float:
    return min(1.0, sum(overlap(s, low, high) for s in slices))


# ---------------------------------------------------------------- one position ----
def entry_costs(slices: list[dict], *, fee_pct: float, tvl_usd: float | None, gas: dict) -> dict:
    tok = token_usd(slices, 1.0)
    return {"gasOpenUsd": open_gas(len(slices), gas, tok > 1e-9),
            "swapInUsd": swap_cost(tok, fee_pct, tvl_usd)}


def mark(slices: list[dict], price: float, fees_usd: float, entry: dict, *, fee_pct: float,
         tvl_usd: float | None, gas: dict) -> dict:
    """What you would walk away with if you closed at `price`, every cost included."""
    capital = sum(s["usd"] for s in slices)
    v, h, tok = value(slices, price), hodl(slices, price), token_usd(slices, price)
    gas_usd = entry["gasOpenUsd"] + close_gas(len(slices), gas, tok > 1e-9)
    swaps = entry["swapInUsd"] + swap_cost(tok, fee_pct, tvl_usd)
    net = v + fees_usd - gas_usd - swaps - capital
    return {"valueUsd": v, "hodlUsd": h, "ilUsd": v - h, "feesUsd": fees_usd, "gasUsd": gas_usd,
            "swapUsd": swaps, "netUsd": net, "netPct": net / capital * 100.0 if capital else 0.0}


# ---------------------------------------------------------------- simulator ----
def simulate(slices: list[dict], *, hours: float, vol_usd_hour: float, sigma_hour: float, fee_pct: float,
             protocol_cut: float, tvl_usd: float | None, pool_liq: float | None, gas: dict,
             stop_loss_pct: float | None = None, points: int = 121) -> dict:
    """Net PnL if the price ends at each level after `hours`.

    Fees assume the price drifts straight from entry to that level with a noise band of half the
    horizon volatility on each side, so an edge position is not credited with full time in range.
    """
    hours = _clamp(float(hours), 0.25, 24 * 30)
    sigma = _clamp(float(sigma_hour), 0.0005, 0.25) * math.sqrt(hours)
    capital = sum(s["usd"] for s in slices)
    entry = entry_costs(slices, fee_pct=fee_pct, tvl_usd=tvl_usd, gas=gas)
    noise = math.exp(0.5 * sigma)

    def at(p: float) -> dict:
        lo, hi = min(1.0, p) / noise, max(1.0, p) * noise
        fees = fee_income(slices, lo, hi, vol_usd_hour * hours, fee_pct=fee_pct, protocol_cut=protocol_cut,
                          pool_liq=pool_liq, tvl_usd=tvl_usd)
        m = mark(slices, p, fees, entry, fee_pct=fee_pct, tvl_usd=tvl_usd, gas=gas)
        return {"pct": (p - 1) * 100, "netUsd": m["netUsd"], "hodlUsd": m["hodlUsd"] - capital,
                "feesUsd": m["feesUsd"], "ilUsd": m["ilUsd"], "tirPct": time_in_range(slices, lo, hi) * 100}

    lo = max(0.02, min(min(s["lo"] for s in slices) * 0.9, math.exp(-2.2 * sigma)))
    hi = max(max(s["hi"] for s in slices) * 1.1, math.exp(2.2 * sigma))
    grid = [lo * (hi / lo) ** (i / (points - 1)) for i in range(points)]
    curve = [at(p) for p in grid]

    def crossings(level: float) -> list[float]:
        out = []
        for a, b in zip(curve, curve[1:]):
            da, db = a["netUsd"] - level, b["netUsd"] - level
            if da == 0 or da * db < 0:
                t = 0.0 if da == db else da / (da - db)
                out.append(round(a["pct"] + (b["pct"] - a["pct"]) * t, 2))
        return out

    # Expected value over a zero-drift lognormal: nothing here predicts direction.
    ev = weight = 0.0
    for i in range(-30, 31):
        z = i / 10
        w = math.exp(-z * z / 2)
        ev += w * at(math.exp(z * sigma - sigma * sigma / 2))["netUsd"]
        weight += w
    stop = None
    if stop_loss_pct:
        below = [x for x in crossings(-abs(stop_loss_pct) / 100 * capital) if x < 0]
        stop = max(below) if below else None
    return {"capitalUsd": capital, "hours": hours, "sigmaPct": sigma * 100, "curve": curve,
            "breakevens": crossings(0.0), "stopPct": stop,
            "scenarios": {"bear": at(math.exp(-sigma)), "base": at(1.0), "bull": at(math.exp(sigma))},
            "evUsd": ev / weight, "entry": entry, "volUsdHour": vol_usd_hour}


def smart_ranges(tape: dict, limit: int = 12) -> dict:
    """Grade S/A wallets' add ranges from an LP tape, as % from the price the tape used."""
    rows = [r for r in (tape or {}).get("rows") or [] if r.get("kind") == "add" and (r.get("smart") or {})]
    good = [r for r in rows if (r["smart"].get("score") or 0) >= 65]
    out = [{"wallet": r.get("wallet"), "score": r["smart"].get("score"), "grade": r["smart"].get("grade"),
            "loPct": r["loPct"], "hiPct": r["hiPct"], "usd": r.get("usd"), "at": r.get("at")}
           for r in good if r.get("loPct") is not None and r.get("hiPct") is not None and not r.get("full")]
    out.sort(key=lambda r: -(r["score"] or 0))
    note = ""
    if not out:
        note = ("Range nggak tersedia di LP tape chain ini." if good else
                "Belum ada wallet grade S/A yang nambah likuiditas di window ini.")
    return {"rows": out[:limit], "gradedAdds": len(good), "note": note}

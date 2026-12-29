"""Top 1% LP Risk Roadmap & Expectancy Guardrails (stdlib only).

Provides:
1. recovery_math(loss_pct): % gain required to recover from a drawdown.
2. suggest_range_width(atr_pct, regime): volatility & bond-regime aware LP half-width guidance.
3. size_position_with_stop(sleeve_usd, stop_loss_pct, max_risk_pct, max_sleeve_pct): stop-based sizing.
4. journal_expectancy(rows): win rate, payoff ratio, expectancy, recovery math & Investor-A trap detector.
5. validate_pretrade_checklist(...): mandatory counter-thesis & high-vol triage checks.
"""
from __future__ import annotations

from typing import Any

REGIME_MULTIPLIERS: dict[str, float] = {
    "calm": 1.0,
    "normal": 1.25,
    "high_vol": 1.6,
    "bond_stress": 1.75,
}


def _to_float(val: Any) -> float | None:
    if val is None or isinstance(val, bool):
        return None
    try:
        v = float(val)
        return v if v == v else None
    except (TypeError, ValueError):
        return None


def recovery_math(loss_pct: float | None) -> float:
    """Return % gain needed to break even after a `loss_pct` drawdown."""
    v = _to_float(loss_pct)
    if v is None:
        return 0.0
    loss = abs(v)
    if loss <= 0.0:
        return 0.0
    if loss >= 100.0:
        return 9999.0
    return round((loss / (100.0 - loss)) * 100.0, 1)


def suggest_range_width(atr_pct: float, regime: str = "normal") -> dict[str, Any]:
    """Recommend LP half-width range (%) scaled by ATR% and macro/vol regime."""
    atr = max(0.0, float(atr_pct or 0.0))
    reg = str(regime or "normal").strip().lower()
    if reg not in REGIME_MULTIPLIERS:
        reg = "normal"
    mult = REGIME_MULTIPLIERS[reg]
    min_hw = round(atr * 1.5 * mult, 1)
    max_hw = round(atr * 3.0 * mult, 1)
    tight_allowed = bool(reg == "calm" and atr <= 4.0)
    return {
        "atrPct": round(atr, 2),
        "regime": reg,
        "multiplier": mult,
        "recommendedHalfWidthPct": {"min": min_hw, "max": max_hw},
        "tightBinsAllowed": tight_allowed,
    }


def size_position_with_stop(
    sleeve_usd: float,
    stop_loss_pct: float,
    max_risk_pct: float = 1.5,
    max_sleeve_pct: float = 15.0,
) -> dict[str, Any]:
    """Compute stop-loss constrained LP position size and cap it to max_sleeve_pct."""
    sleeve = max(0.0, float(sleeve_usd or 0.0))
    sl = max(0.1, abs(float(stop_loss_pct or 0.0)))
    max_risk = max(0.0, float(max_risk_pct or 0.0))
    max_sleeve = max(0.0, float(max_sleeve_pct or 0.0))

    risk_budget_usd = sleeve * (max_risk / 100.0)
    by_stop_usd = risk_budget_usd / (sl / 100.0)
    by_cap_usd = sleeve * (max_sleeve / 100.0)
    rec_usd = round(min(by_stop_usd, by_cap_usd), 2)
    pos_sleeve_pct = round((rec_usd / sleeve) * 100.0, 2) if sleeve > 0 else 0.0
    max_loss_usd = round(rec_usd * (sl / 100.0), 2)

    return {
        "sleeveUsd": round(sleeve, 2),
        "stopLossPct": round(sl, 2),
        "maxRiskPct": round(max_risk, 2),
        "maxSleevePct": round(max_sleeve, 2),
        "recommendedPositionUsd": rec_usd,
        "positionSleevePct": pos_sleeve_pct,
        "maxLossUsd": max_loss_usd,
        "stopRecoveryGainPct": recovery_math(sl),
    }


def journal_expectancy(rows: list[dict[str, Any]]) -> dict[str, Any]:
    """Compute LP journal expectancy, payoff ratio, recovery math & Investor-A trap flag."""
    valid: list[tuple[float | None, float | None, bool]] = []
    for r in rows or []:
        if not isinstance(r, dict):
            continue
        usd = _to_float(r.get("pnlUsd") if "pnlUsd" in r else r.get("pnl_usd"))
        pct = _to_float(r.get("pnlPct") if "pnlPct" in r else r.get("pnl_pct"))
        if usd is None and pct is None:
            continue
        valid.append((usd, pct, bool(r.get("even"))))

    n = len(valid)
    if n == 0:
        return {
            "tradesN": 0,
            "wins": 0,
            "losses": 0,
            "winRatePct": None,
            "avgWinUsd": 0.0,
            "avgLossUsd": 0.0,
            "payoffRatio": None,
            "expectancyUsd": 0.0,
            "profitFactor": None,
            "worstLossPct": 0.0,
            "recoveryNeededPct": 0.0,
            "investorATrap": False,
            "verdict": "NO DATA",
        }

    win_usds: list[float] = []
    loss_usds: list[float] = []
    neg_pcts: list[float] = []
    wins = 0
    losses = 0

    for usd, pct, even in valid:
        metric = 0.0 if even else usd if usd is not None else (pct or 0.0)
        if metric > 0:
            wins += 1
            if usd is not None:
                win_usds.append(usd)
        elif metric < 0:
            losses += 1
            if usd is not None:
                loss_usds.append(abs(usd))
        if pct is not None and pct < 0:
            neg_pcts.append(pct)

    win_rate = wins / n
    loss_rate = losses / n
    win_rate_pct = round(wins / (wins + losses) * 100.0, 1) if wins + losses else 0.0
    avg_win_usd = round(sum(win_usds) / len(win_usds), 2) if win_usds else 0.0
    avg_loss_usd = round(sum(loss_usds) / len(loss_usds), 2) if loss_usds else 0.0
    payoff_ratio = round(avg_win_usd / avg_loss_usd, 2) if avg_loss_usd > 0 else None
    expectancy_usd = round((win_rate * avg_win_usd) - (loss_rate * avg_loss_usd), 2)
    gross_win = sum(win_usds)
    gross_loss = sum(loss_usds)
    profit_factor = round(gross_win / gross_loss, 2) if gross_loss > 0 else None
    worst_loss_pct = round(min(neg_pcts), 2) if neg_pcts else 0.0
    recovery_needed_pct = recovery_math(worst_loss_pct)

    investor_a_trap = bool(
        (win_rate_pct >= 65.0 and expectancy_usd < 0.0)
        or (win_rate_pct >= 50.0 and payoff_ratio is not None and payoff_ratio < 0.5 and losses >= 2)
    )

    if investor_a_trap:
        verdict = "INVESTOR-A TRAP (TAIL LOSS)"
    elif expectancy_usd > 0.0 and (payoff_ratio is None or payoff_ratio >= 1.0):
        verdict = "ASYMMETRIC EDGE"
    elif expectancy_usd > 0.0:
        verdict = "POSITIVE · WATCH TAIL LOSS"
    else:
        verdict = "NEGATIVE EXPECTANCY"

    return {
        "tradesN": n,
        "wins": wins,
        "losses": losses,
        "winRatePct": win_rate_pct,
        "avgWinUsd": avg_win_usd,
        "avgLossUsd": avg_loss_usd,
        "payoffRatio": payoff_ratio,
        "expectancyUsd": expectancy_usd,
        "profitFactor": profit_factor,
        "worstLossPct": worst_loss_pct,
        "recoveryNeededPct": recovery_needed_pct,
        "investorATrap": investor_a_trap,
        "verdict": verdict,
    }


def validate_pretrade_checklist(
    deposit_usd: float,
    counter_thesis: str = "",
    vol_triage_note: str = "",
    high_vol_mode: bool = False,
    large_threshold_usd: float = 1000.0,
) -> dict[str, Any]:
    """Validate mandatory pre-trade discipline before opening large or high-vol LP campaigns."""
    dep = max(0.0, float(deposit_usd or 0.0))
    thr = max(0.0, float(large_threshold_usd or 0.0))
    need_ct = dep >= thr
    need_vt = bool(high_vol_mode)

    missing: list[str] = []
    errors: list[str] = []

    if need_ct and not str(counter_thesis or "").strip():
        missing.append("counter_thesis")
        errors.append(f"Wajib isi counter_thesis untuk campaign >= ${thr:,.0f}.")
    if need_vt and not str(vol_triage_note or "").strip():
        missing.append("vol_triage_note")
        errors.append("Wajib isi vol_triage_note saat high_vol_mode aktif.")

    return {
        "ok": len(missing) == 0,
        "missing": missing,
        "errors": errors,
        "requiresCounterThesis": need_ct,
        "requiresVolTriage": need_vt,
    }

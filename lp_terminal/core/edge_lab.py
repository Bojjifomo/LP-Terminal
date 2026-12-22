"""Empirical Edge Lab: does an edge survive without its best token, and would a stop or a time limit
have helped? Leave-One-Token-Out (LOTO) on closed trades.

Real and paper trades are loaded by two separate functions and are never put in one list.
"""
from __future__ import annotations

from pathlib import Path

from . import journal, paper_arena

STOPS = (None, 5.0, 10.0, 15.0, 20.0, 30.0)
HOLDS = (None, 6.0, 12.0, 24.0, 48.0, 72.0)
MIN_TOKENS, MIN_TRADES = 8, 20


def real_trades(data_dir: Path) -> dict:
    """data/journal.jsonl only."""
    rows, no_pnl = [], 0
    for r in journal.load(Path(data_dir)):
        pct, usd = paper_arena.num(r.get("pnlPct")), paper_arena.num(r.get("pnlUsd"))
        if pct is None:
            no_pnl += 1
            continue
        path = [(p[0] / 60, p[2]) for p in r.get("pricePath") or [] if isinstance(p, list) and len(p) >= 3]
        rows.append({"token": paper_arena.token_key(r), "symbol": str(r.get("symbol") or "?"), "pct": pct, "usd": usd,
                     "hours": paper_arena.num(r.get("heldHours")), "path": path})
    return {"source": "real", "trades": rows, "missingPnl": no_pnl}


def paper_trades(data_dir: Path, strategy: str = "you", results: list[dict] | None = None) -> dict:
    """data/paper_arena_history.jsonl only."""
    rows = []
    for r in results if results is not None else paper_arena.load_history(Path(data_dir)):
        ids = [s["id"] for s in r["strategies"]]
        if strategy not in ids:
            continue
        i, cap = ids.index(strategy), r["capitalUsd"]
        s = r["strategies"][i]
        path = [((p[0] - r["t0"]) / 3600, p[2 + i] / cap * 100) for p in r.get("curve") or []]
        rows.append({"token": paper_arena.token_key(r), "symbol": r["symbol"], "pct": s["netPct"], "usd": s["netUsd"],
                     "hours": r["hours"], "path": path})
    return {"source": "paper", "trades": rows, "missingPnl": 0}


def replay(trade: dict, stop: float | None, hold: float | None) -> float:
    """PnL % under an exit rule. It exits at the first recorded point past the limit, at that point's
    PnL, never at the exact stop level: a gap through the stop costs what it cost."""
    for h, pct in trade["path"]:
        if (stop is not None and pct <= -stop) or (hold is not None and h >= hold):
            return pct
    return trade["pct"]


def _stats(p: list[float]) -> dict:
    wins, losses = [x for x in p if x > 0], [x for x in p if x < 0]
    return {"n": len(p), "expPct": sum(p) / len(p) if p else None, "winPct": len(wins) / len(p) * 100 if p else None,
            "avgWinPct": sum(wins) / len(wins) if wins else None, "avgLossPct": sum(losses) / len(losses) if losses else None}


def analyse(data: dict) -> dict:
    trades = data["trades"]
    tokens = sorted({t["token"] for t in trades})
    base = _stats([t["pct"] for t in trades])
    loto = []
    for tok in tokens:
        rest = [t["pct"] for t in trades if t["token"] != tok]
        mine = [t for t in trades if t["token"] == tok]
        loto.append({"token": tok, "symbol": mine[0]["symbol"], "n": len(mine), "tokenExpPct": _stats([t["pct"] for t in mine])["expPct"],
                     "expWithoutPct": _stats(rest)["expPct"]})
    loto.sort(key=lambda r: r["expWithoutPct"] if r["expWithoutPct"] is not None else 0)
    without = [r["expWithoutPct"] for r in loto if r["expWithoutPct"] is not None]
    worst = min(without) if without else None
    enough = len(tokens) >= MIN_TOKENS and len(trades) >= MIN_TRADES
    if not trades:
        verdict = "NO DATA"
    elif not enough:
        verdict = "DATA KURANG"
    elif base["expPct"] > 0 and worst > 0:
        verdict = "EDGE BERTAHAN"
    elif base["expPct"] > 0:
        verdict = "TERGANTUNG SATU KOIN"
    else:
        verdict = "EKSPEKTASI NEGATIF"
    return {"ok": True, "source": data["source"], "missingPnl": data["missingPnl"], "tokens": len(tokens), "minTokens": MIN_TOKENS,
            "minTrades": MIN_TRADES, "enough": enough, "base": base, "worstWithoutPct": worst, "loto": loto, "verdict": verdict,
            "replay": _replay_grid([t for t in trades if len(t["path"]) >= 2]), "withPath": sum(len(t["path"]) >= 2 for t in trades)}


def _replay_grid(trades: list[dict]) -> dict:
    """Every rule on every trade, plus the honest number: each token is scored with the rule that was
    best on the OTHER tokens, so the rule never saw the trades it is judged on."""
    tokens = sorted({t["token"] for t in trades})
    out = {"n": len(trades), "tokens": len(tokens), "grid": [], "heldOut": None}
    if not trades:
        return out
    rules = [(s, h) for s in STOPS for h in HOLDS]
    pnl = {r: [replay(t, *r) for t in trades] for r in rules}
    mean = lambda xs: sum(xs) / len(xs)  # noqa: E731
    out["grid"] = [{"stop": s, "hold": h, "expPct": mean(pnl[(s, h)])} for s, h in rules]
    if len(tokens) >= 2:
        scored, picks = [], {}
        for tok in tokens:
            train = [i for i, t in enumerate(trades) if t["token"] != tok]
            best = max(rules, key=lambda r: mean([pnl[r][i] for i in train]))     # ties keep the simpler rule
            picks[best] = picks.get(best, 0) + 1
            scored += [pnl[best][i] for i, t in enumerate(trades) if t["token"] == tok]
        (s, h), n = max(picks.items(), key=lambda kv: kv[1])
        held, plain = mean(scored), mean(pnl[(None, None)])
        out["heldOut"] = {"expPct": held, "baselinePct": plain, "gainPct": held - plain, "topRule": {"stop": s, "hold": h},
                          "topRuleTokens": n, "enough": len(tokens) >= MIN_TOKENS and len(trades) >= MIN_TRADES}
    return out


def view(data_dir: Path, source: str, strategy: str = "you") -> dict:
    if source == "real":
        return analyse(real_trades(data_dir))
    if source != "paper":
        raise ValueError("source harus real atau paper")
    if strategy not in paper_arena.ORDER:
        raise ValueError("strategi nggak dikenal")
    return {**analyse(paper_trades(data_dir, strategy)), "strategy": strategy}


def sample_view(source: str) -> dict:
    """Made-up trades for the empty state. Labelled, never stored."""
    res, _ = paper_arena.sample_results(5)
    return {**analyse({**paper_trades(Path("."), "you", res), "source": source}), "sample": True, "strategy": "you"}

"""Unified multi-chain trade journal & review analytics (data/journal.jsonl)."""
from __future__ import annotations

import csv
import io
import json
import time
from collections import defaultdict
from pathlib import Path


def _path(data_dir: Path) -> Path:
    return Path(data_dir) / "journal.jsonl"


def record(data_dir: Path, entry: dict) -> None:
    p = _path(data_dir)
    p.parent.mkdir(parents=True, exist_ok=True)
    with open(p, "a") as f:
        f.write(json.dumps(entry, default=str) + "\n")


def load(data_dir: Path, chain: str | None = None) -> list[dict]:
    p = _path(data_dir)
    if not p.is_file():
        return []
    out = []
    for ln in p.read_text().splitlines():
        try:
            row = json.loads(ln)
            if chain and chain != "all" and row.get("chain") != chain:
                continue
            out.append(row)
        except ValueError:
            continue
    return out


def review(rows: list[dict], days: float | None = None, now: float | None = None) -> dict:
    now = now or time.time()
    if days:
        cut = now - days * 86400
        rows = [r for r in rows if (r.get("ts") or 0) >= cut]
    valid = [r for r in rows if r.get("pnlPct") is not None]
    total_usd = sum(float(r.get("pnlUsd") or 0) for r in valid)
    even = sum(1 for r in valid if r.get("even"))
    wins = [r for r in valid if float(r["pnlPct"]) > 0 and not r.get("even")]
    by_coin: dict[str, list[dict]] = defaultdict(list)
    by_chain: dict[str, list[dict]] = defaultdict(list)
    for r in valid:
        by_coin[f"{r.get('chain', '?')}:{r.get('symbol') or '?'}"].append(r)
        by_chain[r.get("chain") or "?"].append(r)
    coins = []
    for key, lst in by_coin.items():
        ch, sym = key.split(":", 1)
        usd = sum(float(x.get("pnlUsd") or 0) for x in lst)
        avg = sum(float(x["pnlPct"]) for x in lst) / len(lst)
        coins.append({"chain": ch, "symbol": sym, "n": len(lst), "pnlUsd": round(usd, 2), "avgPct": round(avg, 2),
                      "wins": sum(1 for x in lst if float(x["pnlPct"]) > 0 and not x.get("even")), "even": sum(1 for x in lst if x.get("even"))})
    coins.sort(key=lambda x: -x["pnlUsd"])
    chains = {ch: {"n": len(lst), "pnlUsd": round(sum(float(x.get("pnlUsd") or 0) for x in lst), 2),
                   "avgPct": round(sum(float(x["pnlPct"]) for x in lst) / len(lst), 2)}
              for ch, lst in by_chain.items()}
    # Per-flag breakdown
    all_flags = sorted({f for r in valid for f in (r.get("flags") or [])})
    rules = []
    best_coin = coins[0]["symbol"] if coins else None
    for fl in all_flags:
        with_f = [r for r in valid if fl in (r.get("flags") or [])]
        without_f = [r for r in valid if fl not in (r.get("flags") or [])]
        if not with_f or not without_f:
            continue
        avg_w = sum(float(x["pnlPct"]) for x in with_f) / len(with_f)
        avg_wo = sum(float(x["pnlPct"]) for x in without_f) / len(without_f)
        no_best_w = [r for r in with_f if r.get("symbol") != best_coin]
        no_best_wo = [r for r in without_f if r.get("symbol") != best_coin]
        holds = (bool(no_best_w and no_best_wo) and
                 ((sum(float(x["pnlPct"]) for x in no_best_w) / len(no_best_w)) <
                  (sum(float(x["pnlPct"]) for x in no_best_wo) / len(no_best_wo))) == (avg_w < avg_wo))
        rules.append({"flag": fl, "nWith": len(with_f), "avgWith": round(avg_w, 2),
                      "nWithout": len(without_f), "avgWithout": round(avg_wo, 2), "holdsWithoutBest": holds})
    from .risk_roadmap import journal_expectancy
    return {
        "n": len(valid), "totalRaw": len(rows), "pnlUsd": round(total_usd, 2),
        "avgPct": round(sum(float(x["pnlPct"]) for x in valid) / len(valid), 2) if valid else None,
        "wins": len(wins), "even": even, "unknown": len(rows) - len(valid),
        "winRatePct": round(len(wins) / (len(valid) - even) * 100, 1) if len(valid) > even else None,
        "expectancy": journal_expectancy(valid),
        "coins": coins, "chains": chains, "rules": rules, "recent": list(reversed(rows[-25:])),
    }


def to_csv(rows: list[dict]) -> str:
    buf = io.StringIO()
    cols = ["ts", "chain", "symbol", "pool", "how", "auto", "depositUsd", "pnlUsd", "pnlPct", "heldHours", "level", "flags", "counterThesis", "volTriageNote"]
    w = csv.DictWriter(buf, fieldnames=cols)
    w.writeheader()
    for r in rows:
        w.writerow({k: ("; ".join(r[k]) if isinstance(r.get(k), list) else r.get(k, "")) for k in cols})
    return buf.getvalue()

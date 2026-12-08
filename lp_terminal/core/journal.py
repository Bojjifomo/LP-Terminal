"""Unified multi-chain trade journal & review analytics (data/journal.jsonl)."""
from __future__ import annotations

import csv
import io
import json
import threading
import time
from collections import defaultdict
from pathlib import Path

_LOCK = threading.Lock()


def _num(val) -> float | None:
    if val is None or val == "":
        return None
    try:
        return float(val)
    except (TypeError, ValueError):
        return None


def normalize_entry(entry: dict) -> dict:
    """Normalize a trade journal record for consistent multi-chain & terminal_bridge.py consumption."""
    out = dict(entry)
    ts = _num(out.get("ts"))
    out["ts"] = ts if ts is not None else time.time()
    if out.get("chain") is not None:
        out["chain"] = str(out["chain"]).strip().lower()
    dep = _num(out.get("depositUsd"))
    pnl_usd = _num(out.get("pnlUsd"))
    pnl_pct = _num(out.get("pnlPct"))
    held_h = _num(out.get("heldHours"))
    if pnl_pct is None and pnl_usd is not None and dep is not None and dep > 0:
        pnl_pct = round(pnl_usd / dep * 100.0, 2)
    elif pnl_usd is None and pnl_pct is not None and dep is not None and dep > 0:
        pnl_usd = round(dep * pnl_pct / 100.0, 2)
    if dep is not None or "depositUsd" in out:
        out["depositUsd"] = round(dep, 2) if dep is not None else None
    if pnl_usd is not None or "pnlUsd" in out:
        out["pnlUsd"] = round(pnl_usd, 2) if pnl_usd is not None else None
    if pnl_pct is not None or "pnlPct" in out:
        out["pnlPct"] = round(pnl_pct, 2) if pnl_pct is not None else None
    if held_h is not None or "heldHours" in out:
        out["heldHours"] = round(held_h, 2) if held_h is not None else None
    return out


def _path(data_dir: Path) -> Path:
    return Path(data_dir) / "journal.jsonl"


def record(data_dir: Path, entry: dict) -> None:
    p = _path(data_dir)
    norm = normalize_entry(entry)
    with _LOCK:
        p.parent.mkdir(parents=True, exist_ok=True)
        with open(p, "a", encoding="utf-8") as f:
            f.write(json.dumps(norm, default=str) + "\n")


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
    wins = [r for r in valid if float(r["pnlPct"]) > 0]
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
                      "wins": sum(1 for x in lst if float(x["pnlPct"]) > 0)})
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
    return {
        "n": len(valid), "totalRaw": len(rows), "pnlUsd": round(total_usd, 2),
        "avgPct": round(sum(float(x["pnlPct"]) for x in valid) / len(valid), 2) if valid else None,
        "winRatePct": round(len(wins) / len(valid) * 100, 1) if valid else None,
        "coins": coins, "chains": chains, "rules": rules, "recent": list(reversed(rows[-25:])),
    }


def to_csv(rows: list[dict]) -> str:
    buf = io.StringIO()
    cols = ["ts", "chain", "symbol", "pool", "how", "auto", "depositUsd", "pnlUsd", "pnlPct", "heldHours", "level", "flags"]
    w = csv.DictWriter(buf, fieldnames=cols)
    w.writeheader()
    for r in rows:
        w.writerow({k: ("; ".join(r[k]) if isinstance(r.get(k), list) else r.get(k, "")) for k in cols})
    return buf.getvalue()

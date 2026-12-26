"""What was closed in the last day and why, so a position never just disappears from the portfolio.

Read-only: the journal says when and with which result, the auto log of the chain says which rule fired.
"""
from __future__ import annotations

import json
import time
from pathlib import Path

from .auto import LOG

DAY, TAIL = 86400, 262144


def _tail(path: Path) -> list[dict]:
    """The last rows of a .jsonl file, without reading a long history."""
    try:
        with open(path, "rb") as f:
            size = f.seek(0, 2)
            f.seek(max(0, size - TAIL))
            lines = f.read().decode("utf-8", "replace").splitlines()
    except OSError:
        return []
    out = []
    for line in lines[1:] if size > TAIL else lines:
        try:
            row = json.loads(line)
        except ValueError:
            continue
        if isinstance(row, dict) and isinstance(row.get("ts"), (int, float)):
            out.append(row)
    return out


def recent(data: Path, chain: str, now: float | None = None, limit: int = 4) -> list[dict]:
    now = now or time.time()
    fires = [r for r in _tail(Path(data) / chain / LOG) if r.get("kind") == "fire" and r.get("action") == "exit"]
    out = []
    for r in reversed(_tail(Path(data) / "journal.jsonl")):
        if r.get("chain") != chain or not 0 <= now - r["ts"] <= DAY:
            continue
        why = None
        if r.get("auto"):                                # the rule fires first, the close is written when it is done
            why = next((f.get("reason") for f in reversed(fires) if 0 <= r["ts"] - f["ts"] <= 900
                        and (f.get("symbol") == r.get("symbol") or not r.get("symbol"))), None)
        out.append({"ts": r["ts"], "symbol": r.get("symbol") or str(r.get("pool") or "?")[:8], "how": r.get("how"),
                    "auto": bool(r.get("auto")), "why": why, "pnlPct": r.get("pnlPct"), "pnlUsd": r.get("pnlUsd")})
        if len(out) == limit:
            break
    return out

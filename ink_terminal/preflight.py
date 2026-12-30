"""Pre-sign gate for Ink and X Layer. Same rules and same circuit breaker as core/preflight.py, with their own read-only probe.

core/preflight.py is protected and its probe only knows the first four chains. `observe`, `watch_build` and
`rejected` already work for any chain id, so they are used as they are and only the probe is new.
"""
from __future__ import annotations

import json
import math
import os
import subprocess
import time
from pathlib import Path

from lp_terminal.core import chains, execution
from lp_terminal.core import preflight as core

CHAIN = (__package__ or "ink_terminal").split("_")[0]
PROBE = Path(__file__).resolve().parent / "executor" / "preflight.mjs"


def probe(pool: str) -> dict:
    env = {k: v for k, v in os.environ.items() if k in ("PATH", "HOME", "NODE_PATH", "NODE_EXTRA_CA_CERTS", chains.CHAINS[CHAIN]["envRpc"], "LP_OFFLINE")}
    env.update(execution.rpc_env.get() or {})
    proc = subprocess.run(["node", str(PROBE), pool, *([] if CHAIN == "ink" else ["--chain", CHAIN])], env=env, capture_output=True, text=True, timeout=10, check=True)
    return json.loads(proc.stdout)


def _trip(reason: str) -> dict:
    core.observe(CHAIN, {"rpc": {"degraded": True}})
    return core.rejected(reason)


def gate(chain: str, pool, decision=None) -> dict | None:
    """None lets the trade continue; anything else is a refusal and nothing was sent."""
    try:
        limit = float(os.getenv("LP_SNAPSHOT_MAX_AGE_SEC", "30"))
        if not 0 < limit <= 300:
            raise ValueError()
    except ValueError:
        return core.rejected("invalid_age_limit")
    if not isinstance(pool, str) or not pool.strip():
        return core.rejected("missing_pool")
    if time.monotonic() < core._until.get(CHAIN, 0):
        return core.rejected("rpc_circuit_open")
    start = time.time()
    if decision is not None:
        if any(decision.get(k) for k in ("error", "partial", "stale", "degraded")):
            return core.rejected("invalid_decision_snapshot")
        stamp = decision.get("t")
        if type(stamp) not in (int, float) or not 0 <= start - stamp <= limit:
            return core.rejected("stale_decision")
        start = min(start, stamp)
    try:
        data = probe(pool)
        if data.get("error") == "invalid_pool":
            return core.rejected("invalid_pool")
        if data.get("error"):
            return _trip("rpc_429" if data["error"] == "429" else "rpc_degraded")
        stamp = data["timestamp"]
        if type(stamp) not in (float, int) or not math.isfinite(stamp) or type(data["tick"]) is not int:
            raise ValueError()
    except Exception:
        return _trip("rpc_degraded")
    if time.monotonic() < core._until.get(CHAIN, 0):       # a concurrent read tripped it during the probe
        return core.rejected("rpc_circuit_open")
    now, deadline = time.time(), min(start, stamp) + limit
    if stamp > now + 2 or now > deadline:
        return core.rejected("stale_snapshot")
    execution.sign_deadline.set(int(deadline * 1000))
    return None

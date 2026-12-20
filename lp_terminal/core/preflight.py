"""Per-chain pre-sign gate. Called under the execution interlock, never from practice mode."""
import json
import math
import os
import re
import subprocess
import time
import threading
from contextlib import contextmanager
from pathlib import Path

from . import execution

PROBE = Path(__file__).resolve().parents[1] / "executors" / "preflight.mjs"
_COOLDOWN = 30
_until = {}
_builds = {}
_lock = threading.Lock()


@contextmanager
def watch_build(chain):
    """Signal concurrent RPC failures to the Node process before its first signature."""
    trace = execution.child_env({})["LP_EXEC_TRACE"]
    marker = Path(trace + ".tripped")
    with _lock:
        marker.unlink(missing_ok=True)
        _builds[chain] = marker
    try:
        yield
    finally:
        with _lock:
            _builds.pop(chain, None)


def rejected(reason):
    return dict(ok=False, stage="preflight", status="not_ready", notReady=True,
                sent=False, retryable=True, reason=reason, error="Preflight: " + reason)


def probe(chain, pool):
    from .. import engines
    if engines._offline():
        raise RuntimeError("Offline")
    if chain == "solana":
        engines._sync_solana_env()
    env = {k: v for k, v in os.environ.items() if k in (
        "PATH", "HOME", "NODE_PATH", "NODE_EXTRA_CA_CERTS", "ALCHEMY_API_KEY",
        "SOLANA_RPC_URL", "RH_RPC_URL", "ELYSIUM_RPC_URL", "BNB_RPC_URL")}
    proc = subprocess.run(["node", str(PROBE), chain, pool], env=env, capture_output=True,
                          text=True, timeout=10, check=True)
    return json.loads(proc.stdout)


def observe(chain, result):
    """Trip on explicit health signals from live reads or executor results, never user input."""
    rpc = result.get("rpc") if isinstance(result, dict) else None
    rpc = rpc if isinstance(rpc, dict) else {}
    error = result.get("error", "") if isinstance(result, dict) else result
    if (rpc.get("degraded") or rpc.get("rateLimited") or rpc.get("status") in (429, "degraded")
            or re.search(r"\b429\b|too many requests|rpc degraded", str(error), re.I)):
        with _lock:
            _until[chain] = time.monotonic() + _COOLDOWN
            if chain in _builds:
                _builds[chain].touch(mode=0o600)


def gate(chain, pool, decision=None):
    try:
        limit = float(os.getenv("LP_SNAPSHOT_MAX_AGE_SEC", "30"))
        if not 0 < limit <= 300:
            raise ValueError()
    except ValueError:
        return rejected("invalid_age_limit")
    if not isinstance(pool, str) or not pool.strip():
        return rejected("missing_pool")
    if time.monotonic() < _until.get(chain, 0):
        return rejected("rpc_circuit_open")
    start = time.time()
    if decision is not None:
        if any(decision.get(k) for k in ("error", "partial", "stale", "degraded")):
            return rejected("invalid_decision_snapshot")
        stamp = decision.get("t")
        if type(stamp) not in (int, float) or not 0 <= start - stamp <= limit:
            return rejected("stale_decision")
        start = min(start, stamp)
    try:
        data = probe(chain, pool)
        if data.get("error") == "invalid_pool" and not data.get("degraded"):
            return rejected("invalid_pool")
        if data.get("error") or data.get("degraded"):
            _until[chain] = time.monotonic() + _COOLDOWN
            return rejected("rpc_429" if data.get("error") == "429" else "rpc_degraded")
        stamp = data["timestamp"]
        point = data["activeBin" if chain == "solana" else "tick"]
        if type(stamp) not in (float, int) or not math.isfinite(stamp) or type(point) is not int:
            raise ValueError()
    except Exception:
        _until[chain] = time.monotonic() + _COOLDOWN
        return rejected("rpc_degraded")
    # A concurrent portfolio read may have tripped the breaker during the probe.
    if time.monotonic() < _until.get(chain, 0):
        return rejected("rpc_circuit_open")
    now = time.time()
    deadline = min(start, stamp) + limit
    if stamp > now + 2 or now > deadline:
        return rejected("stale_snapshot")
    execution.sign_deadline.set(int(deadline * 1000))
    return None

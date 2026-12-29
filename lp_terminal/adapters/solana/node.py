"""Bridge to the Node executor (Meteora SDK) and a raw-transaction relay.

The executor builds, simulates and sends with the key in .env (DLMM_PRIVATE_KEY or
DLMM_KEYPAIR). The key is read by the Node process only; Python and the browser only
ever see the wallet's address.
"""
from __future__ import annotations

import json
import os
import shutil
from pathlib import Path

from . import DATA, HOME, REPO

EXECUTOR = REPO / "lp_terminal" / "executors" / "solana"
MODULES = (EXECUTOR / "node_modules", HOME / "executor" / "node_modules")
PUBLIC_RPC = "https://api.mainnet-beta.solana.com"
USAGE_LOG = DATA / "rpc_usage.jsonl"


def rpc_url() -> str:
    return os.environ.get("SOLANA_RPC_URL") or PUBLIC_RPC


def modules() -> Path | None:
    """The folder that holds the Meteora SDK: next to the scripts, or the one the old layout installed."""
    return next((p for p in MODULES if (p / "@meteora-ag" / "dlmm").exists()), None)


def ready() -> str | None:
    """None when the executor can run, else what is missing."""
    if not shutil.which("node"):
        return "Node.js belum ada (brew install node)"
    if not modules():
        import shlex
        return f"jalanin sekali: cd {shlex.quote(str(EXECUTOR))} && npm install"
    return None


def environment() -> dict:
    """What an executor script starts with, the way to its SDK included."""
    found = modules()
    return {**os.environ, "SOLANA_RPC_URL": rpc_url(), **({"NODE_PATH": str(found)} if found else {})}


def log_rpc(script: str, args: list[str], result: dict) -> None:
    """Keep how many RPC requests a run made, so `python -m dlmm_terminal rpc` can show what the
    Helius free tier is spent on."""
    from lp_terminal.core import node_runner
    node_runner.record(USAGE_LOG, REPO / "rpc_monitor" / "meter.py", "dlmm_terminal",
                       lambda: [os.environ.get("SOLANA_RPC_URL") or "", PUBLIC_RPC], script, args, result)


def last_json(stdout: str) -> dict | None:
    line = next((l for l in reversed(stdout.strip().splitlines()) if l.startswith("{")), None)
    try:
        return json.loads(line) if line else None
    except json.JSONDecodeError:
        return None


def run(script: str, args: list[str], timeout: int = 240, on_step=None) -> dict:
    missing = ready()
    if missing:
        return {"ok": False, "error": missing, "stage": "prepare", "sent": False, "retryable": True}
    from lp_terminal.core import node_runner    # here, so the pages still open where only this part can't load
    res = node_runner.run(["node", str(EXECUTOR / script), *args], environment(), timeout=timeout, on_step=on_step)
    log_rpc(script, args, res)
    return res


_wallet_cache: dict = {}


def key_configured() -> bool:
    return bool(os.environ.get("DLMM_PRIVATE_KEY") or os.environ.get("DLMM_KEYPAIR"))


def trade_wallet(force: bool = False) -> dict:
    """{"ok", "pubkey"} for the key in .env, worked out by the executor. The key itself never
    leaves the Node process; only its public address comes back. Worked out again when the key
    in the environment changes (the web re-reads .env), and a failure is retried after 20 s."""
    import hashlib
    import time
    fp = hashlib.sha256((os.environ.get("DLMM_PRIVATE_KEY", "") + "|" + os.environ.get("DLMM_KEYPAIR", "")).encode()).hexdigest()
    hit = _wallet_cache.get("v")
    stale = not hit or hit["fp"] != fp or (not hit["res"].get("ok") and time.time() - hit["t"] > 20)
    if force or stale:
        res = run("wallet.mjs", [], timeout=60) if key_configured() else {"ok": False, "error": "no key"}
        _wallet_cache["v"] = {"fp": fp, "t": time.time(), "res": res}
    return _wallet_cache["v"]["res"]


def ladder_args(pool: str, sol: float, slices: int, bottom: float, top: float = 0, strategy: str = "spot") -> list[str]:
    return ["--pool", pool, "--sol", str(sol), "--slices", str(int(slices)), "--bottom", str(bottom),
            "--top", str(top), "--strategy", strategy]

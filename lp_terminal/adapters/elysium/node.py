"""Bridge to the Node executor (ethers), which holds the key and signs.

ELYSIUM_PRIVATE_KEY is handed to Node in its environment. Python and the browser only
ever see the address that comes back. RH_PRIVATE_KEY is never read.
"""
from __future__ import annotations

import hashlib
import os
import shutil
import time
from pathlib import Path

from lp_terminal.core import node_runner

from . import DATA, HOME, REPO

EXECUTOR = REPO / "lp_terminal" / "executors" / "evm"
MODULES = (EXECUTOR / "node_modules", HOME / "executor" / "node_modules")
USAGE_LOG = DATA / "rpc_usage.jsonl"


def ready() -> str | None:
    if not shutil.which("node"):
        return "Node.js belum ada (brew install node)"
    if not modules():
        import shlex
        return f"jalanin sekali: cd {shlex.quote(str(EXECUTOR))} && npm install"
    return None


def modules() -> Path | None:
    """The folder that holds ethers: the shared EVM one, or the one the old layout installed."""
    return node_runner.ethers(MODULES)


def run(script: str, args: list[str], timeout: int = 300, on_progress=None) -> dict:
    """Run one executor script. `on_progress(dict)` gets each step it reports while it runs."""
    missing = ready()
    if missing:
        return {"ok": False, "error": missing, "stage": "prepare", "sent": False, "retryable": True}
    env = dict(os.environ)
    env.pop("RH_PRIVATE_KEY", None)     # never let the Robinhood key sign an Elysium tx by accident
    found = modules()
    if found:
        env["NODE_PATH"] = str(found)

    def step(msg, hash_=None, ok=None):
        try:
            on_progress({"msg": msg, "hash": hash_, "ok": ok})
        except Exception:
            pass

    res = node_runner.run(["node", str(EXECUTOR / script), *args], env, timeout=timeout,
                          on_step=step if on_progress else None, plain=False)
    from . import chain
    node_runner.record(USAGE_LOG, REPO / "rpc_monitor" / "meter.py", "elysium_terminal", lambda: list(reversed(chain.rpc_urls())),
                       script, args, res)
    return res


def key_configured() -> bool:
    return bool((os.environ.get("ELYSIUM_PRIVATE_KEY") or "").strip())


_wallet_cache: dict = {}


def trade_wallet(force: bool = False) -> dict:
    fp = hashlib.sha256(os.environ.get("ELYSIUM_PRIVATE_KEY", "").encode()).hexdigest()
    hit = _wallet_cache.get("v")
    stale = not hit or hit["fp"] != fp or (not hit["res"].get("ok") and time.time() - hit["t"] > 20)
    if force or stale:
        res = run("wallet.mjs", [], timeout=60) if key_configured() else {"ok": False, "error": "no key"}
        _wallet_cache["v"] = {"fp": fp, "t": time.time(), "res": res}
    return _wallet_cache["v"]["res"]


def ladder_args(pool: str, usd: float, slices: int, top: float, bottom: float, hype_usd: float | None) -> list[str]:
    a = ["--pool", pool, "--usd", str(usd), "--slices", str(int(slices)), "--top", str(top), "--bottom", str(abs(bottom))]
    if hype_usd:
        a += ["--hypeusd", str(hype_usd)]
    return a

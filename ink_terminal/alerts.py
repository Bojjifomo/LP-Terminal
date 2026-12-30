"""Telegram alert for an Ink or X Layer trade that needs a human look. core/notify.py only accepts the first four chains."""
from __future__ import annotations

import os
import threading
import time

from lp_terminal.core import notify

CHAIN = (__package__ or "ink_terminal").split("_")[0]
_lock = threading.Lock()
_recent: dict = {}


def critical(position, result: dict) -> bool:
    """Best effort, once per operation per minute. Fixed words and public ids only, never raw error text."""
    try:
        status = result.get("status") if result.get("status") in ("partial", "confirmation_unknown") else "requiresAttention"
        if status == "requiresAttention" and not result.get("requiresAttention"):
            return False
        pid = "".join(c for c in str(position or "") if c.isalnum() or c in "-_")[:44] or "unassigned"
        txs = list(dict.fromkeys(notify.hashes({k: result.get(k) for k in ("hashes", "txs", "hash", "steps", "results", "swap", "claim")})))
        text = "\n".join(["LP TERMINAL | " + status, "Chain: " + CHAIN, "Position: " + pid, "Failed / uncertain: " + notify._stage(result.get("stage") or result.get("step")),
                          "Transactions: " + ("\n".join(txs[:32]) or "unknown"), "Check receipts and reconcile before retrying."])
        if any(v and v in text for k, v in os.environ.items() if k.endswith(("_PRIVATE_KEY", "_KEYPAIR", "_API_KEY", "_BOT_TOKEN", "_BEARER_TOKEN"))):
            return False
        key, now = result.get("operationId") or (pid, status, tuple(txs)), time.monotonic()
        with _lock:
            for old in [k for k, t in _recent.items() if t <= now]:
                del _recent[old]
            if key in _recent or not notify._enqueue(text):
                return False
            _recent[key] = now + 60
        return True
    except Exception:
        return False

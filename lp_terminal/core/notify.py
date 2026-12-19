"""Multi-chain Telegram notification helper (optional, uses TELEGRAM_BOT_TOKEN & TELEGRAM_CHAT_ID)."""
from __future__ import annotations

import json
import os
import urllib.request
import queue
import re
import threading
import time

from .execution import hashes


def send(text: str) -> bool:
    if os.getenv("LP_OFFLINE", "").lower() in ("1", "true", "yes"):
        return False
    token = os.environ.get("TELEGRAM_BOT_TOKEN", "").strip()
    chat = os.environ.get("TELEGRAM_CHAT_ID", "").strip()
    if not token or not chat:
        return False
    try:
        req = urllib.request.Request(
            f"https://api.telegram.org/bot{token}/sendMessage",
            data=json.dumps({"chat_id": chat, "text": text[:3900], "disable_web_page_preview": True}).encode(),
            headers={"Content-Type": "application/json"},
        )
        with urllib.request.urlopen(req, timeout=10) as r:
            return r.status == 200
    except Exception:
        return False


# Critical events only. Never forward arbitrary error strings, URLs, tokens or request objects.
_lock = threading.Lock()
_recent = {}
_pending = queue.Queue(maxsize=64)
_worker = None


def _deliver():
    while True:
        text = _pending.get()
        try:
            send(text)
        except Exception:
            pass  # The local interlock remains authoritative even during a Telegram outage.
        finally:
            _pending.task_done()
        time.sleep(1.1)


def _enqueue(text):
    global _worker
    if os.getenv("LP_OFFLINE", "").lower() in ("1", "true", "yes") or not all(os.getenv(k) for k in ("TELEGRAM_CHAT_ID", "TELEGRAM_BOT_TOKEN")):
        return False
    if not _worker or not _worker.is_alive():
        _worker = threading.Thread(target=_deliver, daemon=True, name="critical-telegram")
        _worker.start()
    _pending.put_nowait(text)
    return True


_STAGES = set("open tight-open reenter flip claim claim_fee swap close close_position closeswap "
              "reopen approve mint cleanup batch executor output exit result transaction auto "
              "reentry verify recovery sell withdrawal remove collect deposit paused resumed".split())


def _stage(value):
    label = value.split(" ", 1)[0].lower() if isinstance(value, str) else ""
    return label if label in _STAGES else "unverified"


def _exposure(value):
    item = value if isinstance(value, dict) else {"amount": value}
    amount = str(item.get("amount", item.get("raw", "")))
    asset = str(item.get("token") or item.get("mint") or "")
    if not re.fullmatch(r"0x[0-9a-fA-F]{40}|[1-9A-HJ-NP-Za-km-z]{32,44}", asset):
        asset = "asset unknown"
    return f"{amount} raw ({asset})" if re.fullmatch(r"[0-9]{1,40}", amount) else "unknown; verify balances"


def critical(chain, position, result):
    """Best effort, once per operation per minute. Never block execution on Telegram."""
    try:
        status = result.get("status")
        if status == "running" and result.get("requiresAttention"):
            status = "confirmation_unknown"
        if status not in ("partial", "confirmation_unknown", "paused", "resumed"):
            if not result.get("requiresAttention"):
                return False
            status = "requiresAttention"
        if chain not in ("elysium", "rh", "solana", "bnb", "global"):
            return False
        switch = chain == "global"
        pid = str(position or "")
        if not re.fullmatch(r"[a-zA-Z0-9_-]{1,44}", pid):
            pid = "unassigned"
        stages = result.get("completedStages") or []
        completed = ", ".join(dict.fromkeys(_stage(s) for s in stages)) if isinstance(stages, list) else ""
        failed = _stage(result.get("stage") or result.get("step"))
        txs = list(dict.fromkeys(hashes({k: result.get(k) for k in (
            "hashes", "txs", "hash", "signature", "signatures", "steps", "results")})))
        lines = ["LP TERMINAL | " + status, "Chain: " + chain, "Position: " + pid]
        if switch:
            lines.append("Global auto-runner " + status)
        else:
            lines.extend(["Completed: " + (completed or "none verified"), "Failed / uncertain: " + failed,
                          "Exposure: " + _exposure(result.get("leftover") or result.get("left")),
                          "Transactions: " + ("\n".join(txs[:32]) or "unknown"),
                          "Check receipts and reconcile before retrying."])
            if len(txs)>32:
                lines.append("More transactions in local review.")
        text = "\n".join(lines)
        if any(v and v in text for k, v in os.environ.items()
               if k.endswith(("_PRIVATE_KEY","_KEYPAIR","_API_KEY","_BOT_TOKEN","_BEARER_TOKEN"))):
            return False
        key = (chain, result.get("operationId") or (pid,status,failed,tuple(txs)))
        with _lock:
            now = time.monotonic()
            for expired in [k for k,t in _recent.items() if t <= now]:
                del _recent[expired]
            if key in _recent or not _enqueue(text):
                return False
            _recent[key] = now + 60
            return True
    except Exception:
        return False

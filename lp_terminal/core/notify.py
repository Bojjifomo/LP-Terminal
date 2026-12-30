"""Phone notifications: Telegram (TELEGRAM_BOT_TOKEN + TELEGRAM_CHAT_ID), ntfy (NTFY_TOPIC), or both."""
from __future__ import annotations

import json
import os
import urllib.request
import queue
import re
import threading
import time

from .execution import hashes


def _telegram_ready() -> bool:
    return all((os.environ.get(k) or "").strip() for k in ("TELEGRAM_BOT_TOKEN", "TELEGRAM_CHAT_ID"))


def _ntfy_url() -> str:
    """NTFY_TOPIC is a topic name on ntfy.sh, or the whole https address of a topic on another server."""
    topic = (os.environ.get("NTFY_TOPIC") or "").strip()
    if re.fullmatch(r"[A-Za-z0-9_-]{6,64}", topic):
        return "https://ntfy.sh/" + topic
    return topic if re.fullmatch(r"https://[A-Za-z0-9.-]+(?::\d+)?/[A-Za-z0-9_-]{1,64}", topic) else ""


def channels() -> list[str]:
    return [name for name, ready in (("telegram", _telegram_ready()), ("ntfy", bool(_ntfy_url()))) if ready]


def urgent(text: str) -> bool:
    return text.startswith(("LP TERMINAL", "🚨"))


def send(text: str) -> bool:
    if os.getenv("LP_OFFLINE", "").lower() in ("1", "true", "yes"):
        return False
    sent = [_send_telegram(text), _send_ntfy(text)]
    return any(sent)


def _send_ntfy(text: str) -> bool:
    url = _ntfy_url()
    if not url:
        return False
    try:
        req = urllib.request.Request(url, data=text[:3900].encode(), headers={
            "Title": "LP Terminal", "Priority": "urgent" if urgent(text) else "default"})
        with urllib.request.urlopen(req, timeout=10) as r:
            return r.status == 200
    except Exception:
        return False


def _send_telegram(text: str) -> bool:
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
    if os.getenv("LP_OFFLINE", "").lower() in ("1", "true", "yes") or not channels():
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
        if chain not in ("elysium", "rh", "solana", "bnb", "ink", "xlayer", "global"):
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


# Why a stop loss that is switched on did not do its work. Fixed words, never an error text of a node.
GUARD_WHY = {
    "price": "PnL posisi nggak kebaca",
    "position": "data posisi nggak lengkap",
    "portfolio": "portfolio nggak bisa dibaca",
    "unconfirmed": "bacaan kedua belum dapat",
    "refused": "pengecekan sebelum kirim nolak",
    "busy": "wallet lagi dipakai transaksi lain",
    "failed": "percobaan nutup gagal, belum ada yang kekirim",
    "reverted": "transaksi nutup revert di chain, auto berhenti",
    "wallet": "wallet atau key belum kebaca",
}


def guard(chain: str, symbol, code: str, minutes: float, hit: bool, pnl=None, stopped: bool = False) -> bool:
    """A stop loss that cannot watch, or that fired and has not closed yet. The caller decides how often."""
    try:
        name = re.sub(r"[^A-Za-z0-9 ._/$-]", "", str(symbol or ""))[:32] or "posisi"
        pct = f" PnL terakhir {float(pnl):+.1f}%." if isinstance(pnl, (int, float)) else ""
        head = f"🚨 Stop {name} ({chain}) KENA tapi belum nutup" if hit else f"🚨 Stop {name} ({chain}) lagi nggak jaga"
        tail = ("Tutup manual sekarang, auto nggak nyoba lagi." if stopped else
                "Terminal nyoba terus. Cek posisinya, tutup manual kalau perlu.")
        return bool(_enqueue(f"{head}, sudah {max(1, round(minutes))} menit.\nSebab: {GUARD_WHY.get(code, 'belum jelas')}.{pct}\n{tail}"))
    except Exception:
        return False

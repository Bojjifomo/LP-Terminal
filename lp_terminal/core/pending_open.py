"""Before a position is opened again: did the previous open, whose outcome was unknown, land after all?

Nothing to press and no lock to clear. The terminal looks the earlier transactions up by itself:
  landed      the new open is refused once, with the hash, because the position is already there
  failed      reverted, or gone from the network: the new open goes on
  still open  a short wait, then a refusal that says so. After GIVE_UP_SEC the new open goes on anyway.
Read-only: it never signs and never sends.
"""
from __future__ import annotations

import json
import time
from pathlib import Path

from . import execution, solana_recovery

OPENS = ("open", "tight-open")
WAIT_SEC, STEP_SEC, GIVE_UP_SEC, GONE_SEC = 20, 4, 600, 90


def _evm_read(chain: str, method: str, params: list):
    from .. import engines
    from . import lptape, rpc_switch
    import os
    if engines._offline():
        raise ValueError("Offline")
    own = (os.environ.get(rpc_switch._ENV[chain]) or "").strip()
    urls = [u for u in dict.fromkeys([own, *rpc_switch._public(chain)]) if u]
    return lptape._evm_rpc_try(urls, method, params, timeout=6.0)


def _evm_state(chain: str, hashes: list[str], age: float, read) -> str:
    """landed | failed | waiting. One landed transaction of an open is enough to call it landed."""
    waiting = False
    for tx in hashes:
        receipt = read(chain, "eth_getTransactionReceipt", [tx])
        if isinstance(receipt, dict) and str(receipt.get("transactionHash") or "").lower() == tx.lower():
            if receipt.get("status") in ("0x1", 1):
                return "landed"
            continue
        # no receipt: still in the queue of a node, or so new that the node has not heard of it
        if age < GONE_SEC or read(chain, "eth_getTransactionByHash", [tx]):
            waiting = True
    return "waiting" if waiting else "failed"


def _open_hashes(directory: Path, item: dict) -> list[str]:
    """Only the transactions that open. An approval that landed is not a position."""
    try:
        log = execution.events(directory / "execution-events.jsonl")
    except (OSError, ValueError):
        log = []
    known = {e.get("hash"): str(e.get("stage") or "") for e in log if isinstance(e, dict)}
    found = list(dict.fromkeys([*(item.get("hashes") or []), *known]))
    return [h for h in found if h and not known.get(h, "").lower().startswith(("approve", "permit", "swap", "sell", "wrap", "tight swap"))]


def _settle(directory: Path, before: dict, status: str) -> None:
    """Close the old record, unless something else touched it meanwhile."""
    state = directory / "execution.json"
    with execution.exclusive(directory / "execution.lock") as free:
        if not free or json.loads(state.read_text()) != before:
            return
        done = {**before, "status": status, "requiresAttention": False, "resolvedAt": time.time()}
        execution.write(directory / f"review-{before.get('operationId') or 'open'}.json", {"automatic": True, "record": done})
        execution.write(state, done)


def _refuse(error: str, hashes: list[str]) -> dict:
    return dict(ok=False, sent=False, retryable=True, stage="previous", status="previous_open", error=error, hashes=hashes)


def refusal(root, chain: str, action: str, params: dict, *, read=_evm_read, sleep=time.sleep, clock=time.time) -> dict | None:
    """None lets the open go on."""
    if action not in OPENS:
        return None
    directory = Path(root) / chain
    state = directory / "execution.json"

    def record() -> dict:
        try:
            return json.loads(state.read_text())
        except (OSError, ValueError):
            return {}
    item = record()
    pool = str(params.get("pool") or "")
    if (item.get("action") not in OPENS or not pool or str(item.get("pool") or "").lower() != pool.lower()
            or not (item.get("status") == "running" or item.get("status") == "confirmation_unknown" and item.get("requiresAttention"))):
        return None
    if item["status"] == "running":                      # a trade that is really running holds the lock and is refused there
        with execution.exclusive(directory / "execution.lock") as free:
            if not free:
                return None
    hashes = _open_hashes(directory, item)
    if not hashes:                                       # the hash is written down before a transaction is sent
        return None
    end = clock() + WAIT_SEC
    while True:
        age = clock() - float(item.get("started") or 0)
        try:
            if chain == "solana":
                solana_recovery.check(Path(root))
                now = record()
                if now.get("operationId") != item.get("operationId"):
                    return None
                done = now.get("status")
                got = ("landed" if done in ("confirmed", "partial") else "waiting" if done in ("confirmation_unknown", "running") else "failed")
            else:
                got = _evm_state(chain, hashes, age, read)
        except Exception:
            got = "unreadable"
        if got == "failed":
            if chain != "solana":
                _settle(directory, item, "expired")
            return None
        if got == "landed":
            if chain != "solana":
                _settle(directory, item, "confirmed")
            return _refuse("Yang tadi ternyata sudah masuk, jadi nggak gue kirim lagi. Cek Portfolio. "
                           "Mau nambah posisi lagi? Tekan buka sekali lagi.", hashes)
        if age >= GIVE_UP_SEC:
            return None
        if clock() >= end:
            return _refuse("Transaksi buka posisi yang tadi masih dicek di chain. Belum gue kirim lagi biar nggak kebuka dua kali."
                           if got == "waiting" else
                           "Transaksi buka posisi yang tadi belum bisa dicek karena RPC nggak jawab. Belum gue kirim lagi.", hashes)
        sleep(STEP_SEC)

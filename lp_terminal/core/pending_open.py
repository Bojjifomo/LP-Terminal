"""Before a position is opened again: did the previous open, whose outcome was unknown, land after all?

Nothing to press and no lock to clear. The terminal looks the earlier transactions up by itself:
  landed      the new open is refused once, with the hash, because the position is already there
  failed      reverted, or its nonce went to another transaction: the new open goes on
  still open  a short wait, then a refusal that says so. After GIVE_UP_SEC the new open goes on anyway.
On EVM a node that does not know a transaction proves nothing: it may wait at another node. When the new open goes on
without proof, its first transaction takes the nonce of the lost one. The chain then runs one of the two, never both.
Read-only: it never signs and never sends.
"""
from __future__ import annotations

import json
import time
from pathlib import Path

from . import execution, solana_recovery

WAIT_SEC, STEP_SEC, GIVE_UP_SEC, GONE_SEC = 20, 4, 600, 90
DEEP = 64                                                # blocks


def _evm_read(chain: str, method: str, params: list):
    from .. import engines
    from . import lptape, rpc_switch
    import os
    if engines._offline():
        raise ValueError("Offline")
    own = (os.environ.get(rpc_switch._ENV[chain]) or "").strip()
    urls = [u for u in dict.fromkeys([own, *rpc_switch._public(chain)]) if u]
    return lptape._evm_rpc_try(urls, method, params, timeout=6.0)


def _landed(receipt, tx: str) -> bool | None:
    """True landed, False reverted, None no receipt."""
    if not isinstance(receipt, dict) or str(receipt.get("transactionHash") or "").lower() != tx.lower():
        return None
    return receipt.get("status") in ("0x1", 1)


def _mined(chain: str, sender: str, read) -> int:
    """How many transactions of this wallet are in blocks, seen from a little back: nodes behind one address differ by some blocks."""
    head = int(read(chain, "eth_blockNumber", []), 16)
    try:
        return int(read(chain, "eth_getTransactionCount", [sender, hex(max(0, head - DEEP))]), 16)
    except Exception:                                    # a node that keeps no older state
        return int(read(chain, "eth_getTransactionCount", [sender, "latest"]), 16)


def _evm_state(chain: str, txs: list[dict], age: float, read) -> str:
    """landed | failed | free | waiting. One landed transaction of an open is enough to call it landed.

    failed  reverted, or another transaction took its nonce: it can never land
    free    no node knows it, but its nonce is unused: it can still land, unless the next open takes that nonce
    """
    state = "failed"
    for tx in txs:
        done = _landed(read(chain, "eth_getTransactionReceipt", [tx["hash"]]), tx["hash"])
        if done:
            return "landed"
        if done is False:
            continue
        if age < GONE_SEC or not _pin([tx]) or read(chain, "eth_getTransactionByHash", [tx["hash"]]):
            state = "waiting"
        elif _mined(chain, tx["from"], read) <= tx["nonce"]:
            state = "waiting" if state == "waiting" else "free"
        elif _landed(read(chain, "eth_getTransactionReceipt", [tx["hash"]]), tx["hash"]):
            return "landed"                              # it went in between the two questions
    return state


def _pin(txs: list[dict]) -> dict | None:
    """What the first transaction of the next open has to replace."""
    known = [t for t in txs if type(t.get("nonce")) is int and t.get("from")]
    if not known:
        return None
    low = min(known, key=lambda t: t["nonce"])
    return {"from": low["from"], "nonce": low["nonce"],
            "hashes": [t["hash"] for t in known if (t["from"], t["nonce"]) == (low["from"], low["nonce"])]}


def _settle(directory: Path, before: dict, operation: str, status: str) -> dict:
    """Close the old record, unless something else touched it meanwhile. Returns the record as it is now."""
    state = directory / "execution.json"
    with execution.exclusive(directory / "execution.lock") as free:
        if not free or json.loads(state.read_text()) != before:
            return before
        if before.get("operationId") == operation:
            done = {**before, "status": status, "requiresAttention": False, "resolvedAt": time.time()}
            execution.write(directory / f"review-{operation or 'open'}.json", {"automatic": True, "record": done})
        else:
            done = {**before, "earlier": [e for e in before.get("earlier") or [] if e.get("operationId") != operation]}
        execution.write(state, done)
        return done


def _refuse(error: str, hashes: list[str]) -> dict:
    return dict(ok=False, sent=False, retryable=True, stage="previous", status="previous_open", error=error, hashes=hashes)


LANDED = ("Yang tadi ternyata sudah masuk, jadi nggak gue kirim lagi. Cek Portfolio. "
          "Mau nambah posisi lagi? Tekan buka sekali lagi.")
WAITING = "Transaksi buka posisi yang tadi masih dicek di chain. Belum gue kirim lagi biar nggak kebuka dua kali."
UNREADABLE = "Transaksi buka posisi yang tadi belum bisa dicek karena RPC nggak jawab. Belum gue kirim lagi."


def refusal(root, chain: str, action: str, params: dict, *, read=_evm_read, sleep=time.sleep, clock=time.time) -> dict | None:
    """None lets the open go on."""
    execution.previous_tx.set(None)
    if action not in execution.OPENS:
        return None
    directory = Path(root) / chain
    state = directory / "execution.json"

    def record() -> dict:
        try:
            return json.loads(state.read_text())
        except (OSError, ValueError):
            return {}
    item = record()
    pool = str(params.get("pool") or "").lower()
    try:
        log = execution.events(directory / "execution-events.jsonl")
    except (OSError, ValueError):
        log = []
    lost = [o for o in execution.lost_opens(item, log) if pool and str(o["pool"]).lower() == pool]
    if not lost:                                         # the hash is written down before a transaction is sent
        return None
    if item["status"] == "running":                      # a trade that is really running holds the lock and is refused there
        with execution.exclusive(directory / "execution.lock") as free:
            if not free:
                return None
    if chain == "solana":
        return _solana(root, item, record, [t["hash"] for t in lost[-1]["txs"]], sleep, clock)
    end = clock() + WAIT_SEC
    while True:
        doubt = ""
        for one in list(lost):
            hashes = [t["hash"] for t in one["txs"]]
            age = clock() - float(one["started"])
            try:
                got = _evm_state(chain, one["txs"], age, read)
            except Exception:
                got = "unreadable"
            if got in ("landed", "failed"):
                item = _settle(directory, item, one["operationId"], "confirmed" if got == "landed" else "expired")
                if got == "landed":
                    return _refuse(LANDED, hashes)
                lost.remove(one)
            elif got != "free" and age < GIVE_UP_SEC:
                doubt = doubt or (WAITING if got == "waiting" else UNREADABLE)
        if not doubt:
            # What is left can still land. The next open takes its nonce, so that only one of the two can.
            execution.previous_tx.set(_pin([t for one in lost for t in one["txs"]]))
            return None
        if clock() >= end:
            return _refuse(doubt, [t["hash"] for one in lost for t in one["txs"]])
        sleep(STEP_SEC)


def _solana(root, item: dict, record, hashes: list[str], sleep, clock) -> dict | None:
    end = clock() + WAIT_SEC
    while True:
        try:
            solana_recovery.check(Path(root))
            now = record()
            if now.get("operationId") != item.get("operationId"):
                return None
            done = now.get("status")
            got = ("landed" if done in ("confirmed", "partial") else "waiting" if done in ("confirmation_unknown", "running") else "failed")
        except Exception:
            got = "unreadable"
        if got == "failed":
            return None
        if got == "landed":
            return _refuse(LANDED, hashes)
        if clock() - float(item.get("started") or 0) >= GIVE_UP_SEC:
            return None
        if clock() >= end:
            return _refuse(WAITING if got == "waiting" else UNREADABLE, hashes)
        sleep(STEP_SEC)

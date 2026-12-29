"""Read-only Solana finality checks for uncertain open/reentry operations.

Never resubmit, rearm an auto rule or treat an unavailable RPC as proof of failure.
"""
import json
import re
import time
import urllib.request

from . import execution


def _read(method, params):
    from .. import engines
    from lp_terminal.adapters.solana.node import rpc_url
    if engines._offline() or method not in (
            "getGenesisHash", "getSignatureStatuses", "getBlockHeight", "getTransaction"):
        raise ValueError("Read unavailable")
    req = urllib.request.Request(rpc_url(), json.dumps({
        "jsonrpc": "2.0", "id": 1, "method": method, "params": params
    }).encode(), {"Content-Type": "application/json"})
    with urllib.request.urlopen(req, timeout=5) as response:
        data = json.load(response)
    if data.get("id") != 1 or "error" in data:
        raise ValueError("Invalid RPC response")
    return data["result"]


def resolve(item, log, read):
    """Return a transition only with evidence for every submitted signature."""
    sends = [e for e in log if e.get("confirmed") is False]
    sigs = [e["hash"] for e in sends]
    if (not sigs or len(sigs) > 256 or len(set(sigs)) != len(sigs)
            or set(sigs) != set(item.get("hashes") or [])
            or any(not re.fullmatch(r"[1-9A-HJ-NP-Za-km-z]{80,90}", s) for s in sigs)
            or any(e.get("hash") not in sigs or type(e.get("confirmed")) is not bool for e in log)):
        return None
    confirmed = {e["hash"] for e in log if e["confirmed"]}
    if confirmed == set(sigs):
        return None  # already known partial, e.g. close succeeded but reopen never submitted
    if not str(read("getGenesisHash", [])).startswith("5eykt4UsFv8P8NJdTREpY1vzqKqZKvdp"):
        return None
    history = True
    try:
        statuses = read("getSignatureStatuses", [sigs, {"searchTransactionHistory": True}])
    except (OSError, ValueError, KeyError):
        history = False
        statuses = read("getSignatureStatuses", [sigs])
    values = statuses["value"]
    if not isinstance(values, list) or len(values) != len(sigs):
        return None
    # One or more confirmed closes followed by a terminal swap. A missing
    # last signature can explain a partial, never unlock or authorize trading.
    close_swap = (item.get("action") in ("reenter","closeswap") and len(sends)>1
                  and sends[-1].get("stage")=="swap"
                  and all(e.get("stage")=="close_position" and e["hash"] in confirmed
                          for e in sends[:-1]))
    outcomes = []
    for event, status in zip(sends, values):
        if status is None:
            # A real matching finalized receipt can also prove an old submission.
            receipt = read("getTransaction", [event["hash"], {
                "commitment": "finalized", "maxSupportedTransactionVersion": 0}])
            if receipt is not None:
                signatures = (receipt.get("transaction") or {}).get("signatures")
                meta = receipt.get("meta")
                if (not isinstance(signatures, list) or not signatures or signatures[0] != event["hash"]
                        or not isinstance(meta, dict) or "err" not in meta):
                    return None
                status = {"confirmationStatus": "finalized", "err": meta["err"]}
        if status is None:
            if not history:
                return None
            # An older trace without expiry evidence must stay locked. Never
            # infer failure from one missing result or a local wall-clock timeout.
            expiry = event.get("lastValidBlockHeight")
            if (type(expiry) is not int or expiry <= 0 or event["hash"] in confirmed
                    or (len(sigs) != 1 and not (close_swap and event is sends[-1]))
                    or not 0 <= time.time()-item["started"] < 1200):
                return None
            height = read("getBlockHeight", [{"commitment": "finalized"}])
            if type(height) is not int or height <= expiry + 32:
                return None
            previous = item.get("missingHeight")
            if previous is None:
                return {"missingHeight": height}
            if type(previous) is not int or height < previous + 8:
                return None
            outcomes.append("expired")
        elif status.get("confirmationStatus") == "finalized" and "err" in status:
            if status["err"] is None:
                outcomes.append("confirmed")
            elif status["err"] and event["hash"] not in confirmed:
                outcomes.append("reverted")
            else:
                return None
        else:
            return None
    progress = execution.ladder_progress(log, [sig for sig, state in zip(sigs, outcomes) if state == "confirmed"])
    extra = {"ladder": progress} if progress else {}
    if close_swap:
        # Even a finalized swap doesn't prove the amount received or a reopen.
        completed = [e["stage"] for e,state in zip(sends,outcomes) if state=="confirmed"]
        return {"status":"partial", "requiresAttention":True, "stage":"swap",
                "swapOutcome":outcomes[-1], "completedStages":completed}
    if all(s == "confirmed" for s in outcomes):
        # A submitted slice is not necessarily the whole ladder.
        if (sends[-1]["stage"] != "open" or sends[-1].get("finalOpen") is not True
                or ("slice" in sends[-1] and (not progress or progress["completed"] != progress["total"]))):
            return {"status": "partial", "requiresAttention": True, **extra}
        return {"status": "confirmed", "requiresAttention": False, **extra}
    if "confirmed" in outcomes or confirmed or item.get("completedStages"):
        return {"status": "partial", "requiresAttention": True, **extra}
    return {"status": outcomes[0], "requiresAttention": False}


def check(root, read=_read):
    directory = root / "solana"
    state = directory / "execution.json"
    trace = directory / "execution-events.jsonl"
    if not state.exists():
        return
    item = json.loads(state.read_text())
    if (item.get("action") not in ("open", "reenter", "closeswap")
            or item.get("status") not in ("confirmation_unknown", "reverted")
            or not item.get("requiresAttention")
            or not re.fullmatch(r"[a-f0-9]{32}", item.get("operationId") or "")):
        return
    log = execution.events(trace)
    transition = resolve(item, log, read)
    if not transition:
        return
    # No network I/O under the signer lock. A manual review or a newer operation wins.
    with execution.exclusive(directory / "execution.lock") as free:
        if not free or json.loads(state.read_text()) != item or execution.events(trace) != log:
            return
        item.update(transition)
        if not item["requiresAttention"]:
            item["resolvedAt"] = time.time()
            if item["status"] == "confirmed" and item.get("fingerprint"):
                item.setdefault("recent", {})[item["fingerprint"]] = time.time() + (
                    86400 if item.get("explicitKey") else 30)
            execution.write(directory / ("review-" + item["operationId"] + ".json"),
                            {"automatic": True, "record": item, "trace": log})
        execution.write(state, item)
        return item["status"]


def monitor(root, invalidate):
    from .. import engines
    if engines._offline():
        return
    while True:
        delay = 8
        try:
            if check(root) in ("confirmed", "reverted", "expired", "partial"):
                invalidate()
        except Exception:
            delay = 30  # unavailable RPC or malformed state stays locked
        time.sleep(delay)

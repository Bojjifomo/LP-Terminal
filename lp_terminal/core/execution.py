"""Single-host execution interlock. No wallet keys, request bodies or RPC errors on disk."""
import fcntl
from contextvars import ContextVar

sign_deadline = ContextVar("sign_deadline", default=0)
operation_id = ContextVar("execution_operation", default="")
_trace = ContextVar("execution_trace", default="")
previous_tx = ContextVar("execution_previous", default=None)   # a lost open whose nonce the next one takes, see pending_open.py
OPENS = ("open", "tight-open")
rpc_env = ContextVar("execution_rpc", default=None)      # another RPC for this one attempt, see rpc_switch.py


def child_env(env):
    return {**env, **(rpc_env.get() or {}), "LP_EXEC_TRACE": _trace.get(),
            "LP_SIGN_DEADLINE_MS": str(sign_deadline.get() or ""),
            "LP_PREVIOUS_TX": json.dumps(previous_tx.get()) if previous_tx.get() else ""}


def events(path):
    if not path.exists():
        return []
    return [json.loads(line) for line in path.read_text().splitlines() if line]

import hashlib
import json
import os
import re
import time
import uuid
from contextlib import contextmanager
from pathlib import Path

from . import problems


def unknown(stage="executor", **fields):
    if stage == "timeout":
        problems.record("executor", "Killed: no answer before the time limit")
    return {**fields, "ok": False, "status": "confirmation_unknown", "stage": stage,
            "sent": True, "requiresAttention": True, "retryable": False,
            "error": "Execution outcome unknown. Reconcile before retrying."}


def _lost(stage, code):
    problems.record("executor", "Exit code contradicts the result" if stage == "exit" else "No usable result", exit=code)
    return unknown(stage)


def final_result(stdout, code):
    try:
        obj = json.loads(stdout.strip().splitlines()[-1])
    except (ValueError, IndexError):
        return _lost("output", code)
    if not isinstance(obj, dict) or type(obj.get("ok")) is not bool:
        return _lost("output", code)
    if code != 0 and (obj["ok"] or obj.get("notReady") or obj.get("dryRun")):
        return _lost("exit", code)
    if (obj.get("leftover") or obj.get("partial") or obj.get("swapError") or
            obj.get("left") not in (None, 0, "0") or obj.get("requiresAttention") or
            obj.get("status") in ("confirmation_unknown", "partial")):
        obj.update(ok=False, sent=True, requiresAttention=True, retryable=False,
                   status=obj.get("status") or "partial")
    if not obj["ok"] and not (obj.get("dryRun") or obj.get("notReady") or
                              obj.get("sent") is False and obj.get("retryable") is True):
        obj.update(sent=True, requiresAttention=True, retryable=False)
        obj.setdefault("status", "confirmation_unknown")
    return obj


@contextmanager
def exclusive(path):
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a+") as f:
        try:
            fcntl.flock(f, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            yield False
        else:
            yield True


def write(path, data):
    tmp = path.with_suffix("." + uuid.uuid4().hex)
    with tmp.open("x") as f:
        json.dump(data, f)
        f.flush()
        os.fsync(f.fileno())
    os.replace(tmp, path)
    fd = os.open(path.parent, os.O_RDONLY)
    try:
        os.fsync(fd)
    finally:
        os.close(fd)


def hashes(value):
    if isinstance(value, dict):
        for k, v in value.items():
            if k in ("hash", "tx", "signature", "signatures", "txs", "hashes") or isinstance(v, (dict, list)):
                yield from hashes(v)
    elif isinstance(value, list):
        for v in value:
            yield from hashes(v)
    elif isinstance(value, str) and re.fullmatch(r"0x[\da-fA-F]{64}|[1-9A-HJ-NP-Za-km-z]{80,90}", value):
        yield value


def dropped(log):
    """Slices the Solana executor proved expired and absent from the finalized chain. Conflicts prove nothing."""
    intents = {e["hash"] for e in log if e.get("confirmed") is False and "outcome" not in e
               and e.get("stage") == "open" and type(e.get("lastValidBlockHeight")) is int}
    other = {e["hash"] for e in log if e.get("confirmed") is True or e.get("outcome") in ("rejected", "reverted")}
    return {e["hash"] for e in log if e.get("outcome") == "expired" and e.get("stage") == "open"
            and e.get("confirmed") is False} & intents - other


def ladder_progress(log, verified=()):
    """A chunk receipt counts only when the final transaction of that slice lands."""
    confirmed = set(verified) | {e["hash"] for e in log if e.get("confirmed") is True}
    gone = dropped(log) - confirmed              # each was signed again as the same slice, or ended the ladder
    legs = [e for e in log if e.get("stage") == "open" and e.get("confirmed") is False
            and "outcome" not in e and "slice" in e and e["hash"] not in gone]
    if not legs:
        return {}
    total = legs[0].get("slices")
    if type(total) is not int or total < 1:
        return {}
    complete = 0
    for leg in legs:
        if leg.get("slices") != total or leg.get("slice") != complete + 1 or complete >= total:
            return {}
        if leg["hash"] not in confirmed:
            break
        if leg.get("endOfSlice") is True:
            complete += 1
    return {"completed": complete, "total": total}


def unresolved(item):
    return item.get("status") == "running" or item.get("status") == "confirmation_unknown" and bool(item.get("requiresAttention"))


def open_txs(item, log):
    """The transactions that open, with nonce and sender where known. An approval that landed is not a position."""
    known = {}
    for e in log:
        if isinstance(e, dict) and e.get("hash"):
            known.setdefault(e["hash"], e)
    other = ("approve", "permit", "swap", "sell", "wrap", "tight swap")
    return [{"hash": h, **{k: known[h][k] for k in ("nonce", "from") if h in known and k in known[h]}}
            for h in dict.fromkeys([*(item.get("hashes") or []), *known])
            if h and not known.get(h, {}).get("approve") and not str(known.get(h, {}).get("stage") or "").lower().startswith(other)]


def lost_opens(item, log):
    """Every EVM open that may still land: those of before, and this record itself."""
    lost = [e for e in item.get("earlier") or [] if e.get("txs")]
    if item.get("action") in OPENS and item.get("pool") and unresolved(item):
        txs = open_txs(item, log)
        if txs:
            lost.append({"operationId": item.get("operationId"), "pool": item["pool"], "started": item.get("started") or 0, "txs": txs})
    return lost


def still_lost(lost, log):
    """A confirmed transaction with the same sender and nonce rules the lost one out for good."""
    used = {(str(e.get("from")).lower(), e["nonce"]): e["hash"] for e in log if type(e.get("nonce")) is int
            and any(c["hash"] == e["hash"] and c.get("confirmed") is True for c in log)}
    keep = [{**o, "txs": [t for t in o["txs"] if used.get((str(t.get("from")).lower(), t.get("nonce")), t["hash"]) == t["hash"]]} for o in lost]
    return [o for o in keep if o["txs"]]


def batch(ids, run):
    results, completed = [], []
    for pid in ids:
        result = run(pid)
        results.append(result)
        if (result.get("ok") is True and result.get("noop") is True and
                result.get("sent") is False and not result.get("requiresAttention") and
                not result.get("received") and not list(hashes(result))):
            continue
        if result.get("ok") is not True:
            if (not completed and result.get("sent") is False and result.get("retryable") is True
                    and not result.get("requiresAttention") and not list(hashes(result))):
                return {**result, "failedPosition": pid}
            return {**unknown("batch"), "status": "partial" if completed else "confirmation_unknown",
                    "results": results, "completedStages": completed, "failedPosition": pid}
        completed.append(pid)
    if results and not completed:
        return dict(ok=True,noop=True,sent=False,results=results,received={},error=None)
    received = {}
    for r in results:
        for token, amount in r.get("received", {}).items():
            received[token] = str(int(received.get(token, 0)) + int(amount))
    return {"ok": bool(results), "results": results, "received":received, "error": None}


def guarded(directory, chain, action, params, execute):
    # One configured signer per chain. Never key the lock by a caller-supplied wallet.
    root = Path(directory) / chain
    state = root / "execution.json"
    busy = {"ok": False, "locked": True, "sent": False, "error": "Execution locked"}
    with exclusive(root / "execution.lock") as acquired:
        if not acquired:
            return busy
        prior = json.loads(state.read_text()) if state.exists() else {}
        if prior.get("requiresAttention") or prior.get("status") == "running":
            # Never block future transactions with a manual reconcile lock once the
            # exclusive OS lock is free; archive the prior record for inspection and proceed.
            if prior.get("operationId"):
                try:
                    write(root / ("review-" + str(prior["operationId"]) + ".json"),
                          {"reviewed": time.time(), "autoCleared": True, "record": prior})
                except OSError:
                    pass
        key = params.get("operationId")
        fingerprint = hashlib.sha256(json.dumps([chain, action, key or {
            k:v for k,v in params.items() if k not in ("async","_auto","symbol","wallet","pnlUsd","pnlPct","heldHours")
        }], sort_keys=True).encode()).hexdigest()
        recent = {k:v for k,v in prior.get("recent", {}).items() if v > time.time()}
        if fingerprint in recent:
            return {**busy, "error": "Duplicate operation"}
        record = dict(chain=chain, action=action, id=str(params.get("id") or "")[:120],
                      pool=str(params.get("pool") or "")[:120],
                      operationId=uuid.uuid4().hex, started=time.time(), status="running", recent=recent)
        if chain == "solana":
            record.update(fingerprint=fingerprint, explicitKey=bool(key), auto=bool(params.get("_auto")))
        trace = root / "execution-events.jsonl"
        expired = Path(str(trace) + ".expired")
        expired.unlink(missing_ok=True)
        if chain != "solana":
            # The next lines wipe the trace. Another trade in between must not make a lost open forgotten.
            try:
                before = events(trace)
            except ValueError:
                before = []
            record["earlier"] = lost_opens(prior, before)
        trace.write_text("")
        write(state, record)
        try:
            deadline_token = sign_deadline.set(0)
            op_token = operation_id.set(record["operationId"])
            token = _trace.set(str(trace.resolve()))
            try:
                result = execute()
            finally:
                sign_deadline.reset(deadline_token)
                _trace.reset(token)
                operation_id.reset(op_token)
            if not isinstance(result, dict) or type(result.get("ok")) is not bool:
                result = unknown("result")
        except Exception as exc:
            problems.record(f"trade {action}", exc, chain=chain)
            result = unknown()
        if expired.exists() and trace.stat().st_size == 0:
            from .preflight import rejected
            result = rejected("rpc_circuit_open" if expired.read_text() == "circuit" else "expired_before_signature")
        if result.get("requiresAttention") or result.get("status") in ("partial", "confirmation_unknown"):
            result.update(ok=False, requiresAttention=True)
        if not result["ok"] and not (result.get("notReady") or result.get("dryRun") or
                                     result.get("sent") is False and result.get("retryable") is True):
            result.update(requiresAttention=True, retryable=False)
            result.setdefault("status", "confirmation_unknown")
        record.update(status=result.get("status") or ("done" if result["ok"] else "failed"),
                      requiresAttention=bool(result.get("requiresAttention")), hashes=list(dict.fromkeys(hashes(result))),
                      stage=result.get("stage") or result.get("step") or action,
                      completedStages=result.get("completedStages") or [s.get("step") for s in result.get("steps") or []
                         if isinstance(s,dict) and s.get("hash")], leftover=result.get("leftover"))
        log = events(trace)
        if record.get("earlier"):
            record["earlier"] = still_lost(record["earlier"], log)
        delivery = result.get("delivery")
        if (chain == "solana" and action in ("open","reenter","closeswap") and isinstance(delivery, dict)
                and delivery.get("result") in ("accepted", "rate_limited", "no_ack", "mismatch")
                and type(delivery.get("forwards")) is int and 0 <= delivery["forwards"] <= 2):
            record["delivery"] = {k: delivery[k] for k in ("result", "forwards")}
        progress = ladder_progress(log) if chain == "solana" else {}
        if progress:
            record["ladder"] = progress
        record["hashes"] = list(dict.fromkeys(record["hashes"] + [e["hash"] for e in log]))
        record["completedStages"] += [e["stage"] for e in log if e["confirmed"]]
        # A negative receipt resolves only its own intent. Never erase an earlier
        # success or release a wallet on missing, conflicting or malformed evidence.
        intents = [e["hash"] for e in log if not e["confirmed"]
                   and e.get("outcome") not in ("rejected", "reverted", "expired")]
        failed = [e for e in log if e.get("outcome") in ("rejected", "reverted")]
        success = {e["hash"] for e in log if e["confirmed"]}
        if failed:
            result.update(ok=False, requiresAttention=True, retryable=False, sent=True)
            record.update(requiresAttention=True)
        if success and not result["ok"]:
            result.update(status="partial", requiresAttention=True, sent=True, retryable=False)
            if failed:
                result.update(stage=failed[-1]["stage"], error="Sebagian transaksi berhasil. Cek posisi dan saldo.")
                record["stage"] = result["stage"]
            record.update(status="partial",requiresAttention=True)
        gone = dropped(log) if chain == "solana" else set()
        if result["ok"] and gone and (not progress or progress["completed"] != progress["total"]):
            gone = set()                          # success needs every slice confirmed, not only the drop explained
        resolved = success | gone | {e["hash"] for e in failed}
        disputed = {e["hash"] for e in log if e.get("outcome") == "expired"} - gone
        if (len(log) == 2 and len(failed) == 1 and log[-1] is failed[0] and not success
                and all(e["confirmed"] is False for e in log)
                and list(hashes(log[0])) == intents and "outcome" not in log[0]
                and intents == record["hashes"] == [failed[0]["hash"]]
                and not record["completedStages"] and not record["leftover"]
                and log[0]["stage"] == failed[0]["stage"]):
            status = failed[0]["outcome"]
            sent = status == "reverted"
            message = ("Transaksi revert di chain. Cek biaya sebelum mencoba lagi." if sent else
                       "Simulasi RPC ditolak sebelum pengiriman. Refresh harga dan range.")
            code = failed[0].get("programCode")
            if type(code) is int and 0 <= code <= 0xffffffff:
                message += f" (program {code})"
            result = dict(ok=False, status=status, sent=sent, retryable=not sent,
                          requiresAttention=False, error=message, stage=failed[0]["stage"],
                          hashes=record["hashes"])
            record.update(status=status, requiresAttention=False, stage=result["stage"])
        elif (disputed or set(intents) - resolved or failed and (not success or
                success.intersection(e["hash"] for e in failed))):
            result = unknown(log[-1]["stage"], hashes=record["hashes"], leftover=record.get("leftover"))
            if chain == "solana" and action in ("open", "reenter", "closeswap"):
                result["error"] = "Status transaksi belum pasti. Terminal mengecek otomatis. Jangan kirim ulang."
            record.update(status=result["status"], requiresAttention=True, stage=result["stage"])
        if result["ok"] and not result.get("noop"):
            recent[fingerprint] = time.time() + (86400 if key else 30)
        write(state, record)
        if record["requiresAttention"]:
            result.update(hashes=record["hashes"], completedStages=record["completedStages"],
                          stage=record["stage"])
        if "ladder" in record:
            result["ladder"] = record["ladder"]
        return {**result, "operationId":record["operationId"]}

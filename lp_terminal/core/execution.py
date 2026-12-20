"""Single-host execution interlock. No wallet keys, request bodies or RPC errors on disk."""
import fcntl
from contextvars import ContextVar

sign_deadline = ContextVar("sign_deadline", default=0)
_trace = ContextVar("execution_trace", default="")


def child_env(env):
    return {**env, "LP_EXEC_TRACE": _trace.get(),
            "LP_SIGN_DEADLINE_MS": str(sign_deadline.get() or "")}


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


def unknown(stage="executor", **fields):
    return {**fields, "ok": False, "status": "confirmation_unknown", "stage": stage,
            "sent": True, "requiresAttention": True, "retryable": False,
            "error": "Execution outcome unknown. Reconcile before retrying."}


def final_result(stdout, code):
    try:
        obj = json.loads(stdout.strip().splitlines()[-1])
    except (ValueError, IndexError):
        return unknown("output")
    if not isinstance(obj, dict) or type(obj.get("ok")) is not bool:
        return unknown("output")
    if code != 0 and (obj["ok"] or obj.get("notReady") or obj.get("dryRun")):
        return unknown("exit")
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


def batch(ids, run):
    results = []
    for pid in ids:
        result = run(pid)
        results.append(result)
        if result.get("ok") is not True:
            return {**unknown("batch"), "status": "partial" if len(results)>1 else "confirmation_unknown",
                    "results": results, "completedStages": ids[:len(results)-1], "failedPosition": pid}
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
            return {**prior, **busy, "requiresAttention": True}
        key = params.get("operationId")
        fingerprint = hashlib.sha256(json.dumps([chain, action, key or {
            k:v for k,v in params.items() if k not in ("async","_auto","symbol","wallet","pnlUsd","pnlPct","heldHours")
        }], sort_keys=True).encode()).hexdigest()
        recent = {k:v for k,v in prior.get("recent", {}).items() if v > time.time()}
        if fingerprint in recent:
            return {**busy, "error": "Duplicate operation"}
        record = dict(chain=chain, action=action, id=str(params.get("id") or "")[:120],
                      operationId=uuid.uuid4().hex, started=time.time(), status="running", recent=recent)
        if chain == "solana":
            record.update(fingerprint=fingerprint, explicitKey=bool(key))
        trace = root / "execution-events.jsonl"
        expired = Path(str(trace) + ".expired")
        expired.unlink(missing_ok=True)
        trace.write_text("")
        write(state, record)
        try:
            deadline_token = sign_deadline.set(0)
            token = _trace.set(str(trace.resolve()))
            try:
                result = execute()
            finally:
                sign_deadline.reset(deadline_token)
                _trace.reset(token)
            if not isinstance(result, dict) or type(result.get("ok")) is not bool:
                result = unknown("result")
        except Exception:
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
        if result["ok"] and not result.get("noop"):
            recent[fingerprint] = time.time() + (86400 if key else 30)
        record.update(status=result.get("status") or ("done" if result["ok"] else "failed"),
                      requiresAttention=bool(result.get("requiresAttention")), hashes=list(dict.fromkeys(hashes(result))),
                      stage=result.get("stage") or result.get("step") or action,
                      completedStages=result.get("completedStages") or [s.get("step") for s in result.get("steps") or []
                         if isinstance(s,dict) and s.get("hash")], leftover=result.get("leftover"))
        log = events(trace)
        record["hashes"] = list(dict.fromkeys(record["hashes"] + [e["hash"] for e in log]))
        record["completedStages"] += [e["stage"] for e in log if e["confirmed"]]
        if log and not result["ok"] and log[-1]["confirmed"]:
            result.update(status="partial", requiresAttention=True, sent=True)
            record.update(status="partial",requiresAttention=True)
        if any(not e["confirmed"] and not any(x["confirmed"] and x["hash"] == e["hash"] for x in log) for e in log):
            result = unknown(log[-1]["stage"], hashes=record["hashes"], leftover=record.get("leftover"))
            if chain == "solana":
                result["error"] = "Status transaksi belum pasti. Terminal mengecek otomatis. Jangan kirim ulang."
            record.update(status=result["status"], requiresAttention=True, stage=result["stage"])
        write(state, record)
        if record["requiresAttention"]:
            result.update(hashes=record["hashes"], completedStages=record["completedStages"],
                          stage=record["stage"])
        return {**result, "operationId":record["operationId"]}

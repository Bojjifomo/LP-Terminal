"""Local-only execution review. Never signs, submits, or rearms rules."""
import json
import time

from . import execution
from .risk_roadmap import validate_pretrade_checklist


def paused(root):
    return (root / "auto-paused").exists()


def pause(root, value):
    if type(value) is not bool:
        raise ValueError("Expected boolean")
    file = root / "auto-paused"
    if value:
        execution.write(file, {"since": time.time()})
    else:
        file.unlink(missing_ok=True)
    return {"ok": True, "paused": paused(root)}


def _record(directory):
    path = directory / "execution.json"
    return json.loads(path.read_text()) if path.exists() else {}


def status(root, stores, practice):
    rows = []
    resolved = last_expiry = None
    for chain, store in stores.items():
        directory = root / chain
        with execution.exclusive(directory / "execution.lock") as free:
            item = _record(directory)
            if chain == "solana" and free and item.get("resolvedAt"):
                summary = {k:item.get(k) for k in ("operationId", "status", "action", "hashes",
                                                    "ladder", "delivery", "started")}
                if item["resolvedAt"] > time.time() - 120:
                    resolved = summary
                # Keep the last expired attempt inspectable after the toast
                # expires. It is history, never a pending item or a retry.
                if item.get("status") == "expired" and item.get("action") == "open":
                    last_expiry = summary
            interrupted = free and item.get("status") == "running"
            if interrupted:
                item.update(status="confirmation_unknown", requiresAttention=True)
            if not free or item.get("requiresAttention"):
                row = {k:item.get(k) for k in ("id","operationId","action","stage","completedStages",
                                                 "hashes","leftover","started","status","auto","swapOutcome","delivery")}
                row.update(chain=chain, locked=not free, requiresAttention=bool(free))
                if not free:
                    row.update(status="running")
                if chain == "solana" and item.get("action") in ("open", "reenter"):
                    row["ladder"] = item.get("ladder")
                    if not free:
                        try:
                            row["ladder"] = execution.ladder_progress(
                                execution.events(directory / "execution-events.jsonl"))
                        except (ValueError, KeyError, OSError):
                            pass  # the executor may still be appending an event
                if interrupted:
                    try:
                        log = execution.events(directory / "execution-events.jsonl")
                        row["hashes"] = list(dict.fromkeys(e["hash"] for e in log))
                        row["completedStages"] = [e["stage"] for e in log if e["confirmed"]]
                    except (ValueError, KeyError):
                        row["hashes"] = []
                if (free and not interrupted and chain == "solana" and row.get("hashes")
                        and row.get("status") == "confirmation_unknown"
                        and row.get("action") in ("open","reenter","closeswap")):
                    row["checking"] = True
                rows.append(row)
        for gid, rule in store.view()["rules"].items():
            if rule.get("status")=="attention" and not any(
                    r["chain"]==chain and r.get("id")==gid for r in rows):
                rows.append(dict(chain=chain,id=gid,action="Auto",status="attention",
                                 requiresAttention=True,locked=False,ruleOnly=True))
    return dict(ok=True,practice=practice,paused=paused(root),items=rows,solanaRecovery=resolved,
                lastSolanaExpiry=last_expiry)


def reconcile(root, chain, body):
    directory = root / chain
    with execution.exclusive(directory / "execution.lock") as free:
        if not free:
            raise ValueError("Still running")
        item = _record(directory)
        if (not item.get("operationId") or body.get("operationId")!=item["operationId"] or
                not (item.get("requiresAttention") or item.get("status")=="running")):
            raise ValueError("Execution changed. Refresh.")
        if body.get("verified") is not True:
            raise ValueError("Review transaction history, balances and positions first")
        # Explicit human attestation, never infer success from a timeout or absence.
        execution.write(directory / ("review-" + item["operationId"] + ".json"),
                        {"reviewed":time.time(),"record":item,
                         "trace":(directory/"execution-events.jsonl").read_text() if
                         (directory/"execution-events.jsonl").exists() else ""})
        item.update(status="reviewed", requiresAttention=False)
        execution.write(directory / "execution.json", item)
    return {"ok": True, "status": "reviewed", "retried": False}


def preview(body):
    from math import isfinite
    value = float(body.get("capital") or 0)
    if not isfinite(value) or value<0:
        raise ValueError("Invalid capital")
    opens = body.get("action") in ("open","tight-open","flip","reenter")
    check = validate_pretrade_checklist(value if opens else 0, body.get("counterThesis",""),
        body.get("volTriageNote",""), opens and body.get("regime") in ("high_vol","high_volatility","high-vol","bond_stress"))
    return {"ok":True,"check":check}

"""What a position really made: the money that left and entered the wallet, read from its own transactions.

Three files in data/, all written by this module only:
  cash_ops.jsonl   one row per trade: which position, which transactions, prices at that moment
  cash_tx.json     per transaction: change of the native coin and of each token in the wallet, and the gas
  cash_seen.json   the positions of the last full read, to notice one that was closed outside the terminal
A journey is one position from its first open to its last close. Re-entry and flip belong to the same journey.
Reads chains, never signs. A price that is not known stays unknown: it is never counted as zero in silence.
"""
from __future__ import annotations

import json
import os
import threading
import time
from collections import defaultdict
from pathlib import Path

from . import chains, execution

TRANSFER = "0xddf252ad1be2c89b69c2b068fc378daa952ba7f163c4a11628f55a4df523b3ef"
DEPOSIT = "0xe1fffcc4923d04b559f4d29a8bfc6cda04eb5b0d3c460751c2402c5c5cc9109c"
WITHDRAWAL = "0x7fcf532c15f0a6db0bd6d0e038bea71d30d808c7d98cb3bf7268a95bf5081b65"
MODIFY = "0xf208f4912782fd25c7f114ca3723a2d5dd6f3bcc3ac8db5af63baa85f711d5ec"      # ModifyLiquidity of a v4 PoolManager
WSOL = "So11111111111111111111111111111111111111112"
CLOSES, MOVES = ("close", "closeswap"), ("reenter", "flip")
GONE_SEC, GIVE_UP_SEC, MAX_BLOCKS = 600, 86400, 200_000
_lock = threading.RLock()


def _num(v):
    try:
        v = float(v)
        return v if v == v and abs(v) != float("inf") else None
    except (TypeError, ValueError):
        return None


def _load(path: Path, default):
    try:
        got = json.loads(path.read_text())
        return got if isinstance(got, type(default)) else default
    except (OSError, ValueError):
        return default


def ops(data) -> list[dict]:
    out = []
    try:
        lines = (Path(data) / "cash_ops.jsonl").read_text().splitlines()
    except OSError:
        return out
    for line in lines:
        try:
            row = json.loads(line)
        except ValueError:
            continue
        if isinstance(row, dict) and row.get("chain") in chains.CHAINS and _num(row.get("ts")):
            out.append(row)
    return sorted(out, key=lambda r: r["ts"])


def _append(data, row: dict) -> None:
    path = Path(data) / "cash_ops.jsonl"
    with _lock:
        path.parent.mkdir(parents=True, exist_ok=True)
        with open(path, "a") as f:
            f.write(json.dumps(row, default=str) + "\n")


def stables(chain: str) -> set[str]:
    c = chains.CHAINS[chain]["contracts"]
    return {str(c[k]) if chain == "solana" else str(c[k]).lower() for k in ("usdc", "usdt", "usdcToken", "usdg") if c.get(k)}


def _mark(row: dict | None) -> dict:
    row = row or {}
    return {k: v for k in ("depositUsd", "feesUsd", "claimedUsd", "ilUsd", "pnlUsd", "valueUsd", "heldHours") if (v := _num(row.get(k))) is not None}


def note(data, chain: str, action: str, params: dict, result: dict, *, wallet: str = "", row: dict | None = None,
         pf: dict | None = None, strategy: str = "") -> None:
    """One trade that reached the chain. Its amounts are read later, by settle()."""
    if result.get("dryRun") or result.get("noop"):
        return
    found = list(dict.fromkeys(execution.hashes(result)))
    if not found and not result.get("ok"):
        return
    row, pf = row or {}, pf or {}
    token = str(params.get("token") or row.get("token") or result.get("token") or "")
    ids = [str(x) for x in (params.get("id"), result.get("newId"), result.get("id")) if x]
    _append(data, {
        "op": str(result.get("operationId") or f"{time.time():.3f}"), "ts": time.time(), "chain": chain, "wallet": wallet, "action": action,
        "auto": bool(params.get("_auto")), "ok": bool(result.get("ok")), "ids": list(dict.fromkeys(ids)), "pool": str(params.get("pool") or row.get("pool") or ""),
        "symbol": str(params.get("symbol") or row.get("symbol") or "")[:40], "token": token if chain == "solana" else token.lower(),
        "strategy": strategy, "hashes": found, "usd": _num(params.get("usd")),
        "px": {"native": _num(pf.get("ethUsd") or pf.get("solUsd") or pf.get("bnbUsd")), "token": _num(row.get("tokenUsd") or row.get("priceUsd")),
               **({"rewards": {w["token"]: w["priceUsd"] for w in row["rewards"] if w.get("priceUsd")}} if row.get("rewards") else {})},
        "mark": _mark(row),
    })


# ------------------------------------------------------------------ one transaction ----
def evm_flow(chain: str, wallet: str, tx: str, read) -> dict | None:
    """Change of the wallet by one transaction. None: the node does not know it (yet)."""
    r = read(chain, "eth_getTransactionReceipt", [tx])
    if not isinstance(r, dict) or not r.get("blockNumber"):
        return None
    me, num = wallet.lower(), lambda v: int(v or "0x0", 16) if isinstance(v, str) else int(v or 0)
    wrapped = str(chains.CHAINS[chain]["contracts"]["wrappedNative"]).lower()
    tokens, minted = defaultdict(int), defaultdict(int)
    wraps = []
    for log in r.get("logs") or []:
        t, at = [str(x).lower() for x in log.get("topics") or []], str(log.get("address") or "").lower()
        if len(t) == 3 and t[0] == TRANSFER:
            n, src, dst = num(log.get("data") if log.get("data") not in ("0x", None) else "0x0"), "0x" + t[1][-40:], "0x" + t[2][-40:]
            tokens[at] += (dst == me) * n - (src == me) * n
            if int(src, 16) == 0 or int(dst, 16) == 0:
                minted[at] += (dst == me) * n - (src == me) * n
        elif len(t) == 2 and at == wrapped and t[0] in (DEPOSIT, WITHDRAWAL) and "0x" + t[1][-40:] == me:
            wraps.append(num(log.get("data")) * (1 if t[0] == DEPOSIT else -1))
    if not minted[wrapped]:                              # some wrapped coins also log a mint: count it once
        tokens[wrapped] += sum(wraps)
    block = num(r["blockNumber"])
    paid_by_me = str(r.get("from") or "").lower() == me
    gas = (num(r.get("gasUsed")) * num(r.get("effectiveGasPrice")) + num(r.get("l1Fee"))) if paid_by_me else 0
    exact = True
    try:
        native = num(read(chain, "eth_getBalance", [wallet, hex(block)])) - num(read(chain, "eth_getBalance", [wallet, hex(block - 1)]))
    except Exception:                                    # the node keeps no old balances: what came back in native coin is not visible
        sent = read(chain, "eth_getTransactionByHash", [tx]) or {}
        native, exact = -(num(sent.get("value")) if num(r.get("status")) else 0) * paid_by_me - gas, False
    out = {}
    for at, n in tokens.items():
        if n:
            out[at] = n / 10 ** num(read(chain, "eth_call", [{"to": at, "data": "0x313ce567"}, "latest"]))
    return {"native": native / 1e18, "gas": gas / 1e18, "tokens": out, "block": block, "ok": num(r.get("status")) == 1, "exact": exact}


def sol_flow(wallet: str, tx: str, read) -> dict | None:
    r = read("solana", "getTransaction", [tx, {"encoding": "jsonParsed", "maxSupportedTransactionVersion": 0, "commitment": "confirmed"}])
    if not isinstance(r, dict) or not isinstance(r.get("meta"), dict):
        return None
    meta = r["meta"]
    keys = [k.get("pubkey") if isinstance(k, dict) else k for k in r["transaction"]["message"]["accountKeys"]]
    i = keys.index(wallet) if wallet in keys else None
    native = (meta["postBalances"][i] - meta["preBalances"][i]) / 1e9 if i is not None else 0.0
    tokens = defaultdict(float)
    for side, sign in (("postTokenBalances", 1), ("preTokenBalances", -1)):
        for b in meta.get(side) or []:
            if b.get("owner") == wallet:
                a = b["uiTokenAmount"]
                tokens[b["mint"]] += sign * int(a["amount"]) / 10 ** int(a["decimals"])
    return {"native": native, "gas": (meta.get("fee") or 0) / 1e9 if i == 0 else 0.0, "tokens": {k: v for k, v in tokens.items() if abs(v) > 1e-12},
            "block": r.get("slot"), "ok": meta.get("err") is None, "exact": True}


def settle(data, read, now: float | None = None, limit: int = 40) -> int:
    """Read the transactions that have no amounts yet. Returns how many are still waiting."""
    now, path = now or time.time(), Path(data) / "cash_tx.json"
    with _lock:
        done = _load(path, {})
    todo = [(o, h) for o in ops(data) for h in o.get("hashes") or [] if f"{o['chain']}:{h}" not in done and o.get("wallet")]
    taken = {(k.split(":", 1)[0], v.get("block")): k for k, v in done.items() if v.get("native")}
    fresh = {}
    for o, h in todo[:limit]:
        key = f"{o['chain']}:{h}"
        try:
            flow = sol_flow(o["wallet"], h, read) if o["chain"] == "solana" else evm_flow(o["chain"], o["wallet"], h, read)
        except Exception:
            flow = None
        if flow is None:
            if now - o["ts"] > GIVE_UP_SEC:
                fresh[key] = {"missing": True}
            continue
        at = (o["chain"], flow["block"])
        if o["chain"] != "solana" and flow["exact"] and taken.setdefault(at, key) != key:
            flow["native"] = 0.0                         # two own transactions in one block share one balance change
        fresh[key] = flow
    if fresh:
        with _lock:
            path.parent.mkdir(parents=True, exist_ok=True)
            execution.write(path, {**_load(path, {}), **fresh})
    return len(todo) - len(fresh)


# ---------------------------------------------------------------- closed outside the terminal ----
def seen(data, chain: str, wallet: str, pf: dict, now: float | None = None) -> list[dict]:
    """Compare a full portfolio read with the one before. Returns the closes that no trade of the terminal explains."""
    if pf.get("error") or pf.get("partial") or pf.get("degraded") or pf.get("stale") or not wallet:
        return []
    now, path, key = now or time.time(), Path(data) / "cash_seen.json", f"{chain}:{wallet.lower()}"
    rows = pf.get("rows") or []
    here = {str(p.get("tokenId")) for r in rows for p in r.get("positions") or []}
    out = []
    with _lock:
        book = _load(path, {})
        old, new = book.get(key) or {}, {}
        for r in rows:
            new[str(r["id"])] = {"id": str(r["id"]), "pool": r.get("pool"), "symbol": r.get("symbol"), "token": r.get("token"), "kind": r.get("kind"),
                                 "manager": r.get("manager"), "tokenIds": [str(p.get("tokenId")) for p in r.get("positions") or []], "at": now, "mark": _mark(r),
                                 "px": {"native": _num(pf.get("ethUsd") or pf.get("solUsd") or pf.get("bnbUsd")), "token": _num(r.get("tokenUsd") or r.get("priceUsd"))}}
        mine = None
        for gid, was in old.items():
            if gid in new or set(was.get("tokenIds") or []) & here:
                continue
            if mine is None:
                mine = [o for o in ops(data) if o["chain"] == chain]
            if any(o["ts"] >= was["at"] - 900 and (gid in o["ids"] or o.get("pool") and o["pool"] == was.get("pool")) for o in mine):
                continue
            if now - was["at"] < GONE_SEC:
                new[gid] = was                           # a long trade of the terminal writes its row when it is done
                continue
            token = str(was.get("token") or "")
            out.append({"op": f"outside-{gid}-{int(was['at'])}", "ts": now, "chain": chain, "wallet": wallet, "action": "close", "auto": False, "ok": True,
                        "outside": True, "ids": [gid], "pool": was.get("pool") or "", "symbol": was.get("symbol") or "", "token": token if chain == "solana" else token.lower(),
                        "strategy": was.get("kind") or "", "hashes": [], "px": was["px"], "mark": was["mark"], "tokenIds": was["tokenIds"], "manager": was.get("manager"),
                        "since": was["at"]})
        if new != old:
            book[key] = new
            path.parent.mkdir(parents=True, exist_ok=True)
            execution.write(path, book)
    return out


def _block_at(chain: str, ts: float, read) -> int:
    at = lambda n: int(read(chain, "eth_getBlockByNumber", [hex(n), False])["timestamp"], 16)
    hi = int(read(chain, "eth_blockNumber", []), 16)
    now, step = at(hi), 1024
    lo = hi
    while lo > 1 and now > ts:
        lo = max(1, lo - step)
        now, step = at(lo), step * 4
    while hi - lo > 16:
        mid = (lo + hi) // 2
        lo, hi = (mid, hi) if at(mid) <= ts else (lo, mid)
    return lo


def find_outside(op: dict, read, get_logs) -> list[str]:
    """The transactions that closed a position in another app, from the history of the position itself."""
    chain = op["chain"]
    if chain == "solana":
        out = []
        for key in op["tokenIds"]:
            for s in read(chain, "getSignaturesForAddress", [key, {"limit": 50}]) or []:
                if (s.get("blockTime") or 0) >= op["since"] - 60:
                    out.append(s["signature"])
        return list(dict.fromkeys(reversed(out)))
    c = chains.CHAINS[chain]["contracts"]
    start, end = _block_at(chain, op["since"] - 60, read), int(read(chain, "eth_blockNumber", []), 16)
    if end - start > MAX_BLOCKS:
        raise ValueError("too long ago")
    word = lambda n: "0x" + f"{int(n):064x}"
    logs = []
    npms = {str(a).lower() for a in (op.get("manager"), c.get("uniV3Npm"), c.get("pancakeV3Npm"), c.get("aeroNpm"), c.get("veloNpm")) if a}
    ids = {word(t) for t in op["tokenIds"]}
    for npm in sorted(npms - {str(c["v4PositionManager"]).lower()}):
        logs += get_logs(chain, npm, [None, sorted(ids)], start, end)
    if len(str(op.get("pool"))) == 66:                   # a v4 pool id
        found = get_logs(chain, c["v4PoolManager"], [MODIFY, op["pool"], word(int(c["v4PositionManager"], 16))], start, end)
        logs += [x for x in found if "0x" + str(x.get("data"))[-64:].lower() in ids]
    return list(dict.fromkeys(x["transactionHash"] for x in sorted(logs, key=lambda x: int(x["blockNumber"], 16))))


def record_outside(data, found: list[dict], read, get_logs) -> None:
    for op in found:
        try:
            op["hashes"] = find_outside(op, read, get_logs)
        except Exception:
            op["hashes"] = []                            # the journey says that it is an estimate
        _append(data, {k: v for k, v in op.items() if k not in ("tokenIds", "manager")})


# ------------------------------------------------------------------ journeys ----
def _usd(chain: str, flow: dict, px: dict, token: str) -> tuple[float, float, bool]:
    """(money in stable and native coin, tokens left at the last price, every price known)"""
    good, wrapped = stables(chain), WSOL if chain == "solana" else str(chains.CHAINS[chain]["contracts"]["wrappedNative"]).lower()
    native = flow.get("native") or 0.0
    money, left, known = 0.0, 0.0, bool(flow.get("exact"))
    for at, n in (flow.get("tokens") or {}).items():
        if at in good:
            money += n
        elif at == wrapped:
            native += n
        elif at == token and px.get("token"):
            left += n * px["token"]
        elif (px.get("rewards") or {}).get(at):              # what a gauge paid
            left += n * px["rewards"][at]
        elif at == token:
            known = known and abs(n) < 1e-12
    if px.get("native"):
        money += native * px["native"]
    elif abs(native) > 1e-12:
        known = False
    return money, left, known


def journeys(data) -> list[dict]:
    txs, out = _load(Path(data) / "cash_tx.json", {}), []
    by_id, by_pool, by_token, last_px = {}, {}, {}, {}
    for o in ops(data):
        chain, act, pool = o["chain"], o["action"], (o.get("pool") or "").lower()
        px = {k: v or last_px.get((chain, k if k == "native" else o.get("token"))) for k, v in {"native": None, "token": None, **(o.get("px") or {})}.items()}
        last_px.update({(chain, "native"): px["native"], (chain, o.get("token")): px["token"]})
        opening = act in ("open", "tight-open")
        j = None if opening else next((by_id[(chain, i)] for i in o["ids"] if (chain, i) in by_id), None) or by_pool.get((chain, pool)) if act not in ("swap", "cleanup") else None
        flows = [(h, txs.get(f"{chain}:{h}")) for h in o.get("hashes") or []]
        if act in ("swap", "cleanup"):                   # sold later: it belongs to the position the token came from
            for h, f in flows:
                home = next((by_token[(chain, t)] for t, n in ((f or {}).get("tokens") or {}).items() if n < 0 and (chain, t) in by_token), None)
                if home:
                    _add(home, o, [(h, f)], px, chain)
            continue
        if j is None or opening or j["closedAt"] and act not in ("claim",):
            if act == "claim" and j is None and not o.get("mark"):
                continue
            j = {"id": (o["ids"] or [o["op"]])[-1], "chain": chain, "symbol": o.get("symbol"), "pool": o.get("pool"), "token": o.get("token"),
                 "strategy": o.get("strategy") or "lainnya", "openedAt": o["ts"], "closedAt": None, "inUsd": 0.0, "outUsd": 0.0, "netUsd": 0.0, "gasUsd": 0.0,
                 "feesUsd": 0.0, "ilUsd": None, "leftUsd": 0.0, "exact": True, "waiting": 0, "outside": False, "auto": False, "steps": []}
            if not opening:                              # opened before this book, or in another app
                dep = (o.get("mark") or {}).get("depositUsd")
                held = (o.get("mark") or {}).get("heldHours") or 0
                j.update(openedAt=o["ts"] - held * 3600, exact=False, inUsd=dep or 0.0, netUsd=-(dep or 0.0), feesUsd=(o.get("mark") or {}).get("claimedUsd") or 0.0,
                         outUsd=(o.get("mark") or {}).get("claimedUsd") or 0.0)
                j["netUsd"] += j["outUsd"]
                j["noBasis"] = dep is None
            out.append(j)
        _add(j, o, flows, px, chain)
        mark = o.get("mark") or {}
        if not opening:
            j["feesUsd"] += mark.get("feesUsd") or 0.0
        if act in (*CLOSES, *MOVES) and mark.get("ilUsd") is not None:
            j["ilUsd"] = (j["ilUsd"] or 0.0) + mark["ilUsd"]
        if act in CLOSES and o.get("ok"):
            j["closedAt"] = o["ts"]
        for i in o["ids"]:
            by_id[(chain, i)] = j
        if pool:
            by_pool[(chain, pool)] = j
        if o.get("token"):
            by_token[(chain, o["token"])] = j
        if o.get("outside"):
            j["outside"] = True
            if not o.get("hashes"):                      # its transactions were not found: the last known value stands in
                back = (mark.get("valueUsd") or 0.0) + (mark.get("feesUsd") or 0.0)
                j["outUsd"] += back
                j["netUsd"] += back
                j["exact"] = False
    for j in out:
        net = j["netUsd"] + j["leftUsd"]
        j["restUsd"] = net - j["feesUsd"] - (j["ilUsd"] or 0.0) + j["gasUsd"]
        j["netUsd"] = net
        days = ((j["closedAt"] or time.time()) - j["openedAt"]) / 86400
        j["capDays"] = j["inUsd"] * max(days, 1 / 24)    # under an hour counts as an hour
        for k in ("inUsd", "outUsd", "netUsd", "gasUsd", "feesUsd", "leftUsd", "restUsd", "ilUsd", "capDays"):
            j[k] = round(j[k], 4) if j[k] is not None else None
    return out


def _add(j: dict, o: dict, flows: list, px: dict, chain: str) -> None:
    usd = gas = 0.0
    for _, f in flows:
        if f is None:
            j["waiting"] += 1
            continue
        if f.get("missing"):
            j["exact"] = False
            continue
        money, left, known = _usd(chain, f, px, o.get("token") or j.get("token") or "")
        j["exact"] = j["exact"] and known
        j["leftUsd"] += left
        usd += money
        gas += (f.get("gas") or 0.0) * (px.get("native") or 0.0)
    opening = o["action"] in ("open", "tight-open")
    if opening:
        j["inUsd"] += max(0.0, -(usd + gas))
    else:
        j["outUsd"] += usd + gas
    j["netUsd"] += usd
    j["gasUsd"] += gas
    j["auto"] = j["auto"] or bool(o.get("auto"))
    j["steps"].append({"ts": o["ts"], "action": o["action"], "auto": bool(o.get("auto")), "outside": bool(o.get("outside")), "usd": round(usd, 4), "gasUsd": round(gas, 4),
                       "hashes": [h for h, _ in flows]})


def _group(rows: list[dict], key) -> list[dict]:
    out = defaultdict(list)
    for j in rows:
        out[key(j)].append(j)
    table = []
    for k, js in out.items():
        cap, s = sum(j["capDays"] for j in js), lambda f, js=js: round(sum(j[f] or 0 for j in js), 2)
        table.append({"key": k, "n": len(js), "wins": sum(j["netUsd"] > 0 for j in js), "netUsd": s("netUsd"), "feesUsd": s("feesUsd"), "ilUsd": s("ilUsd"),
                      "gasUsd": s("gasUsd"), "restUsd": s("restUsd"), "feeDayPct": round(s("feesUsd") / cap * 100, 3) if cap else None,
                      "netDayPct": round(s("netUsd") / cap * 100, 3) if cap else None, "exact": all(j["exact"] for j in js)})
    return sorted(table, key=lambda r: -(r["netDayPct"] if r["netDayPct"] is not None else -1e9))


def day_start(now: float) -> float:
    return time.mktime((*time.localtime(now)[:3], 0, 0, 0, 0, 0, -1))


def today(data, now: float | None = None) -> float:
    """Net result of the journeys that ended today, local time."""
    now = now or time.time()
    return round(sum(j["netUsd"] for j in journeys(data) if j["closedAt"] and j["closedAt"] >= day_start(now) and not j.get("noBasis")), 2)


def view(data, days: float = 30, now: float | None = None) -> dict:
    now = now or time.time()
    every = journeys(data)
    closed = [j for j in every if j["closedAt"] and (not days or j["closedAt"] >= now - days * 86400)]
    good = [j for j in closed if not j["waiting"] and not j.get("noBasis")]
    total = {k: round(sum(j[k] or 0 for j in good), 2) for k in ("netUsd", "feesUsd", "ilUsd", "gasUsd", "restUsd", "inUsd")}
    return {"ok": True, "days": days, "n": len(good), "wins": sum(j["netUsd"] > 0 for j in good), "waiting": sum(1 for j in closed if j["waiting"]), "total": total,
            "strategies": _group(good, lambda j: j["strategy"]), "pools": _group(good, lambda j: f"{j['chain']}|{j['symbol'] or (j['pool'] or '?')[:8]}"),
            "journeys": sorted(closed, key=lambda j: -j["closedAt"])[:60], "open": len(every) - sum(1 for j in every if j["closedAt"]),
            "since": min((j["openedAt"] for j in every), default=None)}

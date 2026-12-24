"""Ink RPC reads used by the pool scanner: batched eth_call, pool facts and v4 pool keys. Read-only."""
from __future__ import annotations

import os
import time

from lp_terminal.adapters.base import http_json
from lp_terminal.core import chains

META = chains.CHAINS["ink"]
C = {k: (v.lower() if isinstance(v, str) else v) for k, v in META["contracts"].items()}
ZERO = "0x" + "0" * 40
DYNAMIC_FEE = 0x800000
HOOK_LP_MASK = 0xF03          # same bits as executor/lib.mjs: the hook runs when liquidity is added or removed
QUOTES = {C["usdc"]: ("USDT0", 6, 5), C["usdcToken"]: ("USDC", 6, 4), C["usdg"]: ("USDG", 6, 3),
          C["wrappedNative"]: ("WETH", 18, 2), ZERO: ("ETH", 18, 1)}
STABLES = {C["usdc"], C["usdcToken"], C["usdg"]}
FACTORIES = {C["uniV3Factory"]: "uni-v3", C["aeroFactory"]: "aero-v3", C["veloFactory"]: "velo-v3"}
SEL = {"poolKeys": "0x86b6be7d", "getSlot0": "0xc815641c", "token0": "0x0dfe1681", "token1": "0xd21220a7", "fee": "0xddca3f43", "tickSpacing": "0xd0c93a7c",
       "slot0": "0x3850c7bd", "factory": "0xc45a0155", "decimals": "0x313ce567", "totalSupply": "0x18160ddd", "balanceOf": "0x70a08231", "unstakedFee": "0xb64cc67b"}
T_INIT = "0xdd466e674ea557f56295e2d0218a125ea4b4f0f6f3307b95f85e6110838d6438"
T_SWAP = "0x40e9cecb9f5f1f1c5b9c97dec2917b7ee92e57ba5563708daca94dd84ad7112f"


def urls(logs: bool = False) -> list[str]:
    """Own RPC first. The public nodes cap eth_getLogs at 1,000 and 10,000 blocks: the wide one leads for logs."""
    own = (os.environ.get(META["envRpc"]) or "").strip()
    pub = list(META["contracts"]["rpcs"])
    if logs:
        pub.sort(key=lambda u: "qnd" not in u)
    return [u for u in [own, *pub] if u]


def rpc(method: str, params: list, *, logs: bool = False, timeout: int = 12):
    last: object = None
    for url in urls(logs):
        try:
            j = http_json(url, body={"jsonrpc": "2.0", "id": 1, "method": method, "params": params}, timeout=timeout)
            if isinstance(j, dict) and j.get("result") is not None:
                return j["result"]
            last = (j or {}).get("error")
        except Exception as exc:
            last = exc
    raise RuntimeError(f"RPC ink {method}: {last}")


def calls(items: list[tuple[str, str]], size: int = 60) -> list[str | None]:
    """Many eth_calls in JSON-RPC batches. A call that reverts is None; a dead node raises."""
    out: list[str | None] = []
    for i in range(0, len(items), size):
        part = items[i:i + size]
        body = [{"jsonrpc": "2.0", "id": k, "method": "eth_call", "params": [{"to": to, "data": data}, "latest"]} for k, (to, data) in enumerate(part)]
        last: object = None
        for url in urls():
            try:
                got = http_json(url, body=body, timeout=15)
                if not isinstance(got, list) or len(got) != len(part) or any((r.get("error") or {}).get("code") in (429, -32005) for r in got):
                    raise RuntimeError("bad batch reply")
                by_id = {r.get("id"): r.get("result") for r in got}
                out += [by_id.get(k) if by_id.get(k) not in ("0x", None) else None for k in range(len(part))]
                break
            except Exception as exc:
                last = exc
        else:
            raise RuntimeError(f"RPC ink batch: {last}")
    return out


def word(hexdata: str | None, i: int = 0, bits: int = 256, signed: bool = False) -> int | None:
    if not hexdata or len(hexdata) < 2 + 64 * (i + 1):
        return None
    v = int(hexdata[2 + 64 * i:2 + 64 * (i + 1)], 16) & ((1 << bits) - 1)
    return v - (1 << bits) if signed and v >> (bits - 1) else v


def addr(hexdata: str | None, i: int = 0) -> str | None:
    v = word(hexdata, i, 160)
    return None if v is None else "0x" + f"{v:040x}"


def _key(cur0, cur1, fee, ts, hooks) -> dict:
    return {"currency0": cur0, "currency1": cur1, "fee": fee, "tickSpacing": ts, "hooks": hooks}


def key_from_init_log(log: dict) -> dict:
    d = log["data"]
    return _key("0x" + log["topics"][2][-40:].lower(), "0x" + log["topics"][3][-40:].lower(), word(d, 0, 24), word(d, 1, 24, True), addr(d, 2))


def v4_key_at_creation(pool: str, created: float, head: tuple[int, float]) -> dict | None:
    """Key of a pool PositionManager has never seen, from its Initialize event. Ink makes one block per second."""
    guess = int(head[0] - (head[1] - created))
    logs = rpc("eth_getLogs", [{"address": C["v4PoolManager"], "topics": [T_INIT, pool], "fromBlock": hex(max(1, guess - 450)), "toBlock": hex(min(head[0], guess + 450))}], logs=True)
    return key_from_init_log(logs[0]) if logs else None


def swap_fees(pools: list[str], head: int, span: int = 3000) -> dict[str, float]:
    """Fee each dynamic-fee v4 pool charged on its latest swap, in percent. slot0 says 0 for a fee set per swap."""
    if not pools:
        return {}
    out: dict[str, float] = {}
    for lg in rpc("eth_getLogs", [{"address": C["v4PoolManager"], "topics": [T_SWAP, pools], "fromBlock": hex(max(1, head - span)), "toBlock": hex(head)}], logs=True, timeout=20):
        fee = word(lg["data"], 5, 24)
        if fee is not None:
            out[lg["topics"][1].lower()] = fee / 10_000
    return out


def head() -> tuple[int, float]:
    b = rpc("eth_getBlockByNumber", ["latest", False])
    return int(b["number"], 16), float(int(b["timestamp"], 16))


def orient(token0: str, token1: str) -> tuple[str, str] | None:
    """(base, quote): the side with the higher quote rank is what a ladder is paid in."""
    a, b = QUOTES.get(token0, ("", 0, 0))[2], QUOTES.get(token1, ("", 0, 0))[2]
    if not a and not b:
        return None
    return (token1, token0) if a > b else (token0, token1)


def enrich(rows: list[dict], static: dict) -> list[dict]:
    """Give every scanned pool its real on-chain facts. A pool the executor cannot trade is dropped.

    `static` ({"pools": {...}, "tokens": {...}}) keeps what never changes, so later scans only read prices and fees.
    """
    pools, tokens = static.setdefault("pools", {}), static.setdefault("tokens", {})
    fresh = [r for r in rows if r["pool"] not in pools]
    v4 = [r for r in fresh if len(r["pool"]) == 66]
    at = head()
    for r, raw in zip(v4, calls([(C["v4PositionManager"], SEL["poolKeys"] + r["pool"][2:52] + "0" * 14) for r in v4])):
        k = _key(addr(raw, 0), addr(raw, 1), word(raw, 2, 24), word(raw, 3, 24, True), addr(raw, 4)) if raw else None
        if (not k or not k["tickSpacing"]) and r.get("createdAt"):
            try:
                k = v4_key_at_creation(r["pool"], r["createdAt"], at)
            except RuntimeError:
                k = None
        if k and k["tickSpacing"]:
            pools[r["pool"]] = {"dex": "v4", "key": k, "t0": k["currency0"], "t1": k["currency1"], "ts": k["tickSpacing"], "hooks": k["hooks"]}
    other = [r for r in fresh if len(r["pool"]) == 42]
    names = ("factory", "token0", "token1", "tickSpacing", "unstakedFee")
    got = calls([(r["pool"], SEL[n]) for r in other for n in names])
    for i, r in enumerate(other):
        fac, t0, t1, ts, cut = got[i * len(names):(i + 1) * len(names)]
        dex = FACTORIES.get(addr(fac) or "")
        pools[r["pool"]] = {"dex": dex, "t0": addr(t0), "t1": addr(t1), "ts": word(ts, 0, 24, True), "hooks": ZERO, "cut": (word(cut) or 0) / 1e6} if dex and ts else {"dex": None}

    live = [r for r in rows if (pools.get(r["pool"]) or {}).get("dex") and orient(pools[r["pool"]]["t0"], pools[r["pool"]]["t1"])]
    need = sorted({t for r in live for t in (pools[r["pool"]]["t0"], pools[r["pool"]]["t1"])} - set(tokens) - set(QUOTES))
    got = calls([(t, SEL[n]) for t in need for n in ("decimals", "totalSupply")])
    for i, t in enumerate(need):
        dec = word(got[2 * i])
        if dec is not None and dec <= 36:
            tokens[t] = {"dec": dec, "supply": (word(got[2 * i + 1]) or 0) / 10 ** dec}
    slots = calls([(C["v4StateView"], SEL["getSlot0"] + r["pool"][2:]) if pools[r["pool"]]["dex"] == "v4" else (r["pool"], SEL["slot0"]) for r in live])
    v3 = [r for r in live if pools[r["pool"]]["dex"] != "v4"]
    fees = {r["pool"]: (word(x) or 0) / 10_000 for r, x in zip(v3, calls([(r["pool"], SEL["fee"]) for r in v3]))}
    dyn = [r["pool"] for r in live if pools[r["pool"]]["dex"] == "v4" and pools[r["pool"]]["key"]["fee"] == DYNAMIC_FEE]
    try:
        for p, f in swap_fees(dyn, at[0]).items():
            pools[p]["lastFee"] = f
    except RuntimeError:
        pass                                    # keep the last fee seen; the pool shows 0% when there is none
    out = []
    for r, slot in zip(live, slots):
        p = pools[r["pool"]]
        base, quote = orient(p["t0"], p["t1"])
        dec = tokens.get(base, {}).get("dec") if base not in QUOTES else QUOTES[base][1]
        if dec is None or not word(slot, 0, 160):
            continue
        dynamic, cut = p["dex"] in ("aero-v3", "velo-v3"), p.get("cut", 0.0)
        if p["dex"] == "v4":
            dynamic = p["key"]["fee"] == DYNAMIC_FEE
            fee = p.get("lastFee", (word(slot, 3) or 0) / 10_000) if dynamic else p["key"]["fee"] / 10_000
            proto = (word(slot, 2) or 0) & 0xFFF
            cut = proto / (proto + fee * 10_000) if proto else 0.0
        else:
            fee = fees[r["pool"]]
            if p["dex"] == "uni-v3":
                den = (word(slot, 5) or 0) & 15
                cut = 1 / den if den else 0.0
        r.update(dex=p["dex"], token=base, quote=quote, quoteSymbol=QUOTES[quote][0], tick=word(slot, 1, 24, True), tickSpacing=p["ts"], hooks=p["hooks"], dynamicFee=dynamic,
                 lpFeePct=round(fee, 4), lpFee=round(fee * 10_000), decimals=dec, quoteDecimals=QUOTES[quote][1], protocolCut=round(cut, 4),
                 key={"currency0": p["t0"], "currency1": p["t1"], "fee": p["key"]["fee"] if p["dex"] == "v4" else round(fee * 10_000), "tickSpacing": p["ts"], "hooks": p["hooks"]},
                 lpBlocked=bool(int(p["hooks"], 16) & HOOK_LP_MASK), supply=tokens.get(base, {}).get("supply"))
        if base in QUOTES:
            r["symbol"] = QUOTES[base][0]
        out.append(r)
    static["t"] = time.time()
    return out

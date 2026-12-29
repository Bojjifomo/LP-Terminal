"""Every LP trade a wallet made on Ink, read from the chain itself. Read-only.

The wallet's transactions are found by where its nonce goes up (batched reads of old blocks), then the money
that left and came back is added up per coin. So fees, price loss, swap slippage and gas are all in the result,
and it does not matter which app or button opened or closed the position. Same method as the Profit screen of
scriptable/Ink Portfolio.js. What was read is kept in a file; a later run reads only the new transactions.
"""
from __future__ import annotations

import time

from lp_terminal.adapters.base import http_json

from .chain import C, META, QUOTES, STABLES, ZERO, addr, word

WETH, PM, NPM4 = C["wrappedNative"], C["v4PoolManager"], C["v4PositionManager"]
NPM3 = {C["uniV3Npm"]: ("uni-v3", C["uniV3Factory"], "0x1698ee82"), C["aeroNpm"]: ("aero-v3", C["aeroFactory"], "0x28af8d0b"),
        C["veloNpm"]: ("velo-v3", C["veloFactory"], "0x28af8d0b")}        # getPool with a uint24 fee, or an int24 tick spacing
ETH_POOLS = ("0x63469b9532e95c3a269d3070a31cf9f5c23204e7", "0xbeb76cc0b8368dc0e4968de92ee0386f2135463f4ab0737edd7c88b9c58430c6")
TRANSFER = "0xddf252ad1be2c89b69c2b068fc378daa952ba7f163c4a11628f55a4df523b3ef"
MODIFY = "0xf208f4912782fd25c7f114ca3723a2d5dd6f3bcc3ac8db5af63baa85f711d5ec"
INCREASE = "0x3067048beee31b25b2f1681f88dac838c8bba36af25bfb2b7cf7473a5847e35f"
DECREASE = "0x26f6a048ee9138f2c0ce266f322cb99228e8d619ae2bff30c67f8dcf9d2377b4"
EMPTY = {"v": 1, "block": 0, "nonce": 0, "txs": [], "nft": {}, "meta": {}, "skipped": 0}
pause = time.sleep


def batch(items: list[tuple[str, list]], revert_ok: bool = False) -> list:
    """Many reads per request. The nodes have a speed limit, so a refusal waits a moment before the next try."""
    out: list = []
    gel, qnd = META["contracts"]["rpcs"][:2]
    while len(out) < len(items):
        last: object = None
        for url, size, wait in ((gel, 100, 0), (gel, 100, 1), (gel, 50, 2.5), (qnd, 15, 1.1), (qnd, 15, 2)):
            if wait:
                pause(wait)
            part = items[len(out):len(out) + size]
            try:
                got = http_json(url, body=[{"jsonrpc": "2.0", "id": i, "method": m, "params": p} for i, (m, p) in enumerate(part)], timeout=20)
                if not isinstance(got, list) or len(got) != len(part):
                    raise RuntimeError(str(got)[:120])
                by_id = {}
                for r in got:
                    err = r.get("error")
                    if err and not (revert_ok and (err.get("code") == 3 or "revert" in str(err.get("message")).lower())) or not err and r.get("result") is None:
                        raise RuntimeError(str(err or "empty answer")[:120])
                    by_id[r["id"]] = None if err or r["result"] == "0x" else r["result"]
                out += [by_id[i] for i in range(len(part))]
                break
            except Exception as exc:
                last = exc
        else:
            raise RuntimeError(f"RPC ink: {last}")
    return out


def _call(to: str, data: str, block: int | str = "latest") -> tuple[str, list]:
    return "eth_call", [{"to": to, "data": data}, block if isinstance(block, str) else hex(block)]


def _slot(pool: str, block: int) -> tuple[str, list]:
    return _call(C["v4StateView"], "0xc815641c" + pool[2:], block) if len(pool) == 66 else _call(pool, "0x3850c7bd", block)


def _pad(a: str) -> str:
    return a[2:].lower().rjust(64, "0")


def _eth(a: str | None, b: str | None) -> float | None:
    """ETH price from two pools that must agree. A wrong price is worse than none."""
    ticks = [word(x, 1, 24, True) for x in (a, b)]
    if None in ticks:
        return None
    p = [1e12 / 1.0001 ** t for t in ticks]
    return sum(p) / 2 if all(10 < x < 1e6 for x in p) and max(p) / min(p) <= 1.03 else None


def _rank(a: str) -> int:
    return QUOTES[a][2] if a in QUOTES else 0


def coin_of(k: dict) -> str | None:
    """What a trade is counted per: the token that is not money. A pool of two money tokens is its own coin."""
    a, b = _rank(k["token0"]), _rank(k["token1"])
    if not a and not b:
        return None
    base = k["token1"] if a > b else k["token0"]
    return k["pool"] if _rank(base) else base


def sent_blocks(wallet: str, lo: int, nonce: int, head: int, head_nonce: int) -> list[int]:
    found, todo = [], [(lo, nonce, head, head_nonce)] if head_nonce > nonce else []
    while todo:
        ask = []
        for g in todo:
            if g[2] - g[0] <= 1:
                found.append(g[2])
            else:
                ask.append((g, sorted({g[0] + (g[2] - g[0]) * i // 4 for i in (1, 2, 3)} - {g[0], g[2]})))
        got = iter(batch([("eth_getTransactionCount", [wallet, hex(b)]) for _, at in ask for b in at]))
        todo = []
        for (lo, a, hi, b), at in ask:
            p, n = lo, a
            for q, m in [*((x, int(next(got), 16)) for x in at), (hi, b)]:
                if m > n:
                    todo.append((p, n, q, m))
                p, n = q, m
    return sorted(found)


def sync(wallet: str, book: dict | None, save) -> dict:
    """Bring `book` up to date; `save(book)` runs after every part, so a stop does not start over."""
    wallet = wallet.lower()
    p = book if book and book.get("v") == 1 else {**EMPTY, "txs": [], "nft": {}, "meta": {}}
    head = int(batch([("eth_blockNumber", [])])[0], 16) - 3            # a second node may lag a little
    head_nonce = int(batch([("eth_getTransactionCount", [wallet, hex(head)])])[0], 16)
    blocks = sent_blocks(wallet, p["block"], p["nonce"], head, head_nonce)
    for i in range(0, len(blocks), 60):
        part = blocks[i:i + 60]
        _read(wallet, p, part)
        p["block"] = part[-1]
        p["nonce"] = int(batch([("eth_getTransactionCount", [wallet, hex(part[-1])])])[0], 16)
        save(p)
    p["block"], p["at"] = max(p["block"], head), time.time()
    save(p)
    return p


def _flows(wallet: str, r: dict) -> dict:
    """What one receipt did: tokens in and out, and liquidity per NFT."""
    me, t = "0x" + _pad(wallet), {"h": r["transactionHash"], "flow": {}, "liq": {}, "pool": {}}
    t["gas"] = int(r["gasUsed"], 16) * int(r["effectiveGasPrice"], 16) + int(r.get("l1Fee") or "0x0", 16)
    for log in r["logs"]:
        a, top, d = log["address"].lower(), [x.lower() for x in log["topics"]], log["data"]
        if not top:
            continue
        if top[0] == TRANSFER and len(top) == 3:
            n = word(d) or 0
            t["flow"][a] = t["flow"].get(a, 0) + (top[2] == me) * n - (top[1] == me) * n
        elif a == PM and top[0] == MODIFY and top[2][-40:] == NPM4[2:]:
            k = f"v4:{word(d, 3)}"
            t["liq"][k] = t["liq"].get(k, 0) + word(d, 2, 256, True)
            t["pool"][k] = top[1]
        elif a in NPM3 and top[0] in (INCREASE, DECREASE):
            k = f"{a}:{int(top[1], 16)}"
            t["liq"][k] = t["liq"].get(k, 0) + word(d) * (1 if top[0] == INCREASE else -1)
    return t


def _read(wallet: str, p: dict, blocks: list[int]) -> None:
    me = "0x" + _pad(wallet)
    raw = batch([q for b in blocks for q in (
        ("eth_getLogs", [{"fromBlock": hex(b), "toBlock": hex(b), "topics": [TRANSFER, None, me]}]),
        ("eth_getLogs", [{"fromBlock": hex(b), "toBlock": hex(b), "topics": [TRANSFER, me]}]),
        ("eth_getBalance", [wallet, hex(b - 1)]), ("eth_getBalance", [wallet, hex(b)]))])
    at = [{"b": b, "hashes": list(dict.fromkeys(x["transactionHash"] for x in raw[4 * i] + raw[4 * i + 1])),
           "eth": int(raw[4 * i + 3], 16) - int(raw[4 * i + 2], 16)} for i, b in enumerate(blocks)]
    quiet = [x for x in at if not x["hashes"] and abs(x["eth"]) > 10 ** 14]          # an ETH-only step leaves no Transfer log
    for x, blk in zip(quiet, batch([("eth_getBlockByNumber", [hex(x["b"]), True]) for x in quiet])):
        x["hashes"] = [t["hash"] for t in blk["transactions"] if str(t["from"]).lower() == wallet]
    asked = [(x, h) for x in at for h in x["hashes"]]
    txs = []
    for (x, _), r in zip(asked, batch([("eth_getTransactionReceipt", [h]) for _, h in asked])):
        if str(r["from"]).lower() == wallet and r["status"] == "0x1":                 # someone else's transfer to us is not a trade
            txs.append({"b": x["b"], **_flows(wallet, r)})
    for x in at:                                                                      # ETH that moved in this block, gas put back
        mine = [t for t in txs if t["b"] == x["b"]]
        moved = x["eth"] + sum(t["gas"] for t in mine)
        if mine and abs(moved) > 10 ** 12:
            target = mine[0] if len(mine) == 1 else next((t for t in mine if not set(t["flow"]) & STABLES), mine[0])
            target["flow"][ZERO] = target["flow"].get(ZERO, 0) + moved
    _pools(p, txs)
    jobs = []
    for t in txs:
        coins = {coin_of(p["nft"][k]) if k in p["nft"] else None for k in t["liq"]} | {a for a, v in t["flow"].items() if v and not _rank(a)}
        if not coins:
            continue                                                                  # money in, money out, a wrap: no trade
        if len(coins) > 1 or None in coins:
            p["skipped"] += 1
            continue
        t["coin"] = coins.pop()
        t["k"] = next((p["nft"][k] for k in t["liq"]), None) or next((x for x in reversed(list(p["nft"].values())) if coin_of(x) == t["coin"]), None)
        jobs.append(t)
    _tokens(p, {a for t in jobs for a in ([t["k"]["token0"], t["k"]["token1"]] if t["k"] else [t["coin"]])})
    facts = iter(batch([q for t in jobs for q in (_call(C["multicall3"], "0x0f28c97d", t["b"]), _slot(ETH_POOLS[0], t["b"]), _slot(ETH_POOLS[1], t["b"]),
                                                  _slot(t["k"]["pool"] if t["k"] else ETH_POOLS[0], t["b"]))], revert_ok=True))
    for t in jobs:
        when, a, b, slot = (next(facts) for _ in range(4))
        eth, coin = _eth(a, b), t["coin"]
        ether = t["flow"].get(ZERO, 0) + t["flow"].get(WETH, 0)
        if when is None or ether and not eth:
            p["skipped"] += 1
            continue
        gas = t["gas"] / 1e18 * (eth or 0)
        p["txs"].append({"h": t["h"], "t": word(when), "coin": coin, "cash": sum(v for a, v in t["flow"].items() if a in STABLES) / 1e6 + ether / 1e18 * (eth or 0) - gas,
                         "tok": t["flow"].get(coin, 0) / 10 ** p["meta"].get(coin, {}).get("dec", 0), "px": _price(p, t["k"], slot, eth) if t["k"] else None,
                         "liq": {k: str(v) for k, v in t["liq"].items() if v}})


def _price(p: dict, k: dict, slot: str | None, eth: float | None) -> float | None:
    """Dollar price of the coin in that block."""
    tick, zero_is_quote = word(slot, 1, 24, True), _rank(k["token0"]) > _rank(k["token1"])
    quote, base = (k["token0"], k["token1"]) if zero_is_quote else (k["token1"], k["token0"])
    m0, m1 = p["meta"].get(k["token0"]), p["meta"].get(k["token1"])
    unit = 1.0 if quote in STABLES else eth
    if tick is None or not m0 or not m1 or not unit or _rank(base):
        return None
    per = 1.0001 ** tick * 10 ** (m0["dec"] - m1["dec"])
    return (1 / per if zero_is_quote else per) * unit


def _pools(p: dict, txs: list[dict]) -> None:
    """Which pool each new NFT belongs to."""
    new = {k: t for t in txs for k in t["liq"] if k not in p["nft"]}
    v4, v3 = [k for k in new if k.startswith("v4:")], [k for k in new if not k.startswith("v4:")]
    keys = batch([_call(NPM4, "0x86b6be7d" + new[k]["pool"][k][2:52].ljust(64, "0")) for k in v4], revert_ok=True)
    for k, h in zip(v4, keys):
        if h:
            p["nft"][k] = {"pool": new[k]["pool"][k], "token0": addr(h), "token1": addr(h, 1)}
    # A closed v3 NFT may be burned: ask in its own block, and one block earlier.
    pos = batch([_call(k[:42], "0x99fbab88" + f"{int(k[43:]):064x}", new[k]["b"] - back) for k in v3 for back in (0, 1)], revert_ok=True)
    seen = [(k, h) for i, k in enumerate(v3) if (h := pos[2 * i] or pos[2 * i + 1])]
    pools = batch([_call(NPM3[k[:42]][1], NPM3[k[:42]][2] + h[2 + 128:2 + 320]) for k, h in seen], revert_ok=True)
    for (k, h), got in zip(seen, pools):
        if got:
            p["nft"][k] = {"pool": addr(got), "token0": addr(h, 2), "token1": addr(h, 3)}


def _tokens(p: dict, tokens: set[str]) -> None:
    for a in tokens & set(QUOTES):
        p["meta"].setdefault(a, {"sym": QUOTES[a][0], "dec": QUOTES[a][1]})
    new = sorted(a for a in tokens - set(p["meta"]) if len(a) == 42)
    got = batch([_call(a, sel) for a in new for sel in ("0x313ce567", "0x95d89b41")], revert_ok=True)
    for i, a in enumerate(new):
        dec, sym = word(got[2 * i]), got[2 * i + 1]
        if dec is None or dec > 36:
            continue
        text = bytes.fromhex((sym or "0x")[2:])
        text = text[64:64 + int.from_bytes(text[32:64], "big")] if len(text) >= 96 else text
        p["meta"][a] = {"sym": text.decode("utf-8", "ignore").strip("\0 ")[:40] or a[:8], "dec": dec}


def trades(p: dict) -> list[dict]:
    """One trade: from the first money into a coin until its LP is closed and its token is sold.

    A few tokens left over do not keep it open; selling them later still counts for that trade."""
    live, last, out = {}, {}, []
    for x in sorted(p["txs"], key=lambda x: x["t"]):
        c = x["coin"]
        t = live.get(c)
        if t is None and c in last and x["tok"] <= 0 and not any(int(v) > 0 for v in x["liq"].values()):
            last[c]["cash"] += x["cash"]
            continue
        if t is None:
            k = next((p["nft"][n] for n in x["liq"] if n in p["nft"]), None)
            sym = p["meta"].get(c, {}).get("sym") or (k and "/".join(p["meta"].get(k[s], {}).get("sym", "?") for s in ("token0", "token1"))) or c[:8]
            t = live[c] = {"symbol": sym, "pool": k["pool"] if k else "", "openedAt": x["t"], "closedAt": None, "cash": 0.0, "tok": 0.0, "top": 0.0, "spent": 0.0, "nfts": {}}
            out.append(t)
        t["cash"] += x["cash"]
        t["tok"] += x["tok"]
        t["spent"], t["top"] = max(t["spent"], -t["cash"]), max(t["top"], t["tok"])
        for n, v in x["liq"].items():
            t["nfts"][n] = t["nfts"].get(n, 0) + int(v)
        small = t["tok"] <= t["top"] * 0.01 or x["px"] is not None and t["tok"] * x["px"] < max(1.0, t["spent"] * 0.02)
        if small and all(v <= 0 for v in t["nfts"].values()):
            t["closedAt"], last[c] = x["t"], t
            del live[c]
    return out


def closed_rows(p: dict) -> list[dict]:
    """Closed trades in the shape of the journal."""
    return [{"ts": t["closedAt"], "chain": "ink", "symbol": t["symbol"], "pool": t["pool"], "how": "close", "depositUsd": round(t["spent"], 2),
             "pnlUsd": round(t["cash"], 4), "pnlPct": round(t["cash"] / t["spent"] * 100, 3), "heldHours": round((t["closedAt"] - t["openedAt"]) / 3600, 2)}
            for t in trades(p) if t["closedAt"] and t["spent"] > 0]

"""Every LP trade a wallet made on Ink, X Layer, Elysium or Robinhood, read from the chain itself. Read-only.

The wallet's transactions are found by where its nonce goes up (batched reads of old blocks), then the money
that left and came back is added up per coin. So fees, price loss, swap slippage and gas are all in the result,
and it does not matter which app or button opened or closed the position. Same method as the Profit screen of
ink_terminal/scriptable/Ink Portfolio.js. What was read is kept in a file; a later run reads only what is new.
"""
from __future__ import annotations

import os
import time
from dataclasses import dataclass, field

from lp_terminal.adapters.base import http_json

from . import chains

ZERO = "0x" + "0" * 40
TRANSFER = "0xddf252ad1be2c89b69c2b068fc378daa952ba7f163c4a11628f55a4df523b3ef"
MODIFY = "0xf208f4912782fd25c7f114ca3723a2d5dd6f3bcc3ac8db5af63baa85f711d5ec"
INCREASE = "0x3067048beee31b25b2f1681f88dac838c8bba36af25bfb2b7cf7473a5847e35f"
DECREASE = "0x26f6a048ee9138f2c0ce266f322cb99228e8d619ae2bff30c67f8dcf9d2377b4"
FEE, SPACING = "0x1698ee82", "0x28af8d0b"                # getPool with a uint24 fee, or an int24 tick spacing
EMPTY = {"v": 1, "block": 0, "nonce": 0, "txs": [], "nft": {}, "meta": {}, "skipped": 0}
pause = time.sleep


@dataclass
class Chain:
    id: str
    nodes: tuple                                         # (url, reads per request, seconds to wait before it), tried in turn
    stables: dict                                        # address -> (symbol, rank): what counts as dollars, 6 decimals
    price_pools: tuple                                   # native coin against a dollar; two must agree
    npm3: dict = field(default_factory=dict)             # v3 position manager -> (factory, getPool)
    gap: float = 0.0                                     # rest after every request
    wide_logs: bool = False                              # the node answers eth_getLogs over the whole chain

    def __post_init__(self):
        c = chains.CHAINS[self.id]["contracts"]
        self.wrapped, self.pm, self.npm4, self.view, self.multicall = (str(c[k]).lower() for k in ("wrappedNative", "v4PoolManager", "v4PositionManager", "v4StateView", "multicall3"))
        sym = chains.CHAINS[self.id]["nativeSymbol"]
        self.quotes = {**{a: (n, 6, r) for a, (n, r) in self.stables.items()}, self.wrapped: ("W" + sym, 18, 2), ZERO: (sym, 18, 1)}

    def rank(self, a: str) -> int:
        return self.quotes[a][2] if a in self.quotes else 0


def _ink() -> Chain:
    c = {k: str(v).lower() for k, v in chains.CHAINS["ink"]["contracts"].items()}
    gel, qnd = chains.CHAINS["ink"]["contracts"]["rpcs"][:2]
    return Chain("ink", ((gel, 100, 0), (gel, 100, 1), (gel, 50, 2.5), (qnd, 15, 1.1), (qnd, 15, 2)),
                 {c["usdc"]: ("USDT0", 5), c["usdcToken"]: ("USDC", 4), c["usdg"]: ("USDG", 3)},
                 ("0x63469b9532e95c3a269d3070a31cf9f5c23204e7", "0xbeb76cc0b8368dc0e4968de92ee0386f2135463f4ab0737edd7c88b9c58430c6"),
                 {c["uniV3Npm"]: (c["uniV3Factory"], FEE), c["aeroNpm"]: (c["aeroFactory"], SPACING), c["veloNpm"]: (c["veloFactory"], SPACING)})



def _xlayer() -> Chain:
    c = {k: str(v).lower() for k, v in chains.CHAINS["xlayer"]["contracts"].items() if isinstance(v, str)}
    own, _, archive = chains.CHAINS["xlayer"]["contracts"]["rpcs"]          # X Layer's own nodes drop old state; dRPC keeps it all, 3 calls per request
    return Chain("xlayer", ((archive, 3, 0), (archive, 3, 2), (own, 10, 2), (archive, 1, 5)),
                 {c["usdc"]: ("USDT0", 5), c["usdcToken"]: ("USDC", 4), c["usdg"]: ("USDG", 3)},
                 ("0x9f73888fb725a3409548bc8d2e42365ac063e148", "0x5d7e3ad08b0c52e460787677b0632cd024df437c"),
                 {c["uniV3Npm"]: (c["uniV3Factory"], FEE)})


ELY, RH = "https://rpc.elysium.kinetiq.xyz", "https://robinhood.drpc.org"      # of the public Robinhood nodes, only this one keeps old state
CHAINS = {
    "ink": _ink(),
    "xlayer": _xlayer(),
    "elysium": Chain("elysium", ((ELY, 20, 0), (ELY, 10, 2), (ELY, 5, 4), (ELY, 5, 10)), {"0xb47c4c8f73f009cc0c0d3f92b388d13e293f0b65": ("USDC", 5)},
                     ("0xec2e846b66eee17bc856129aa9e9b1baee4d521d", "0xd329b88ba62483918c3f6c9421178345cf9eebc2",
                      "0xb3032695ffb0a66e6342876dd2386835471466cb2bb70f341947d98a69e265cc"),
                     {"0xc6dc519451f58dfd27bb2920eefae57597bd91f5": ("0x7266c0ecff2a687b4ad0ead7b24840929540b697", FEE),
                      "0xf025e0fe9e331a0ef05c2ad3c4e9c64b625cda6f": ("0x1707327f626496a7b5b3872e7e4d2879df7d7a9f", FEE)}, gap=0.45, wide_logs=True),
    "rh": Chain("rh", ((RH, 3, 0), (RH, 3, 1), (RH, 3, 3), (RH, 3, 8)), {"0x5fc5360d0400a0fd4f2af552add042d716f1d168": ("USDG", 5)},
                ("0x52e65b17fb6e5ba00ed806f37afcd2daa50271ca", "0x69bfaf19c9f377bb306a89aed9f6b07e2c1a8d9a")),
}
_poor: set[str] = set()                                  # own RPCs that refused old blocks or batches: not asked again


def word(hexdata: str | None, i: int = 0, bits: int = 256, signed: bool = False) -> int | None:
    if not hexdata or len(hexdata) < 2 + 64 * (i + 1):
        return None
    v = int(hexdata[2 + 64 * i:2 + 64 * (i + 1)], 16) & ((1 << bits) - 1)
    return v - (1 << bits) if signed and v >> (bits - 1) else v


def addr(hexdata: str | None, i: int = 0) -> str | None:
    v = word(hexdata, i, 160)
    return None if v is None else f"0x{v:040x}"


def _ask(url: str, part: list, revert_ok: bool) -> list:
    got = http_json(url, body=[{"jsonrpc": "2.0", "id": i, "method": m, "params": p} for i, (m, p) in enumerate(part)], timeout=20)
    if not isinstance(got, list) or len(got) != len(part):
        raise RuntimeError(str(got)[:120])
    by_id = {}
    for r in got:
        err = r.get("error")
        if err and not (revert_ok and (err.get("code") == 3 or "revert" in str(err.get("message")).lower())) or not err and r.get("result") is None:
            raise RuntimeError(str(err or "empty answer")[:120])
        by_id[r["id"]] = None if err or r["result"] == "0x" else r["result"]
    return [by_id[i] for i in range(len(part))]


def batch(c: Chain, items: list[tuple[str, list]], revert_ok: bool = False) -> list:
    """Many reads per request. The nodes have a speed limit, so a refusal waits a moment before the next try."""
    out: list = []
    own = (os.environ.get(chains.CHAINS[c.id]["envRpc"]) or "").strip()
    if own.startswith("http") and own not in _poor and own not in {n[0] for n in c.nodes}:
        try:
            while len(out) < len(items):
                out += _ask(own, items[len(out):len(out) + 30], revert_ok)
            return out
        except Exception:
            _poor.add(own)                               # its own error may hold the key: never shown
    step = 0                                             # the size that worked stays for the rest of this call
    while len(out) < len(items):
        last: object = None
        for turn in range(len(c.nodes) + 1):
            url, size, wait = c.nodes[min(step, len(c.nodes) - 1)]
            if turn:
                pause(max(wait, 1))
            try:
                out += _ask(url, items[len(out):len(out) + size], revert_ok)
                break
            except Exception as exc:
                last, step = exc, step + 1
        else:
            raise RuntimeError(f"RPC {c.id}: {last}")
        if c.gap:
            pause(c.gap)
    return out


def _call(to: str, data: str, block: int | str = "latest") -> tuple[str, list]:
    return "eth_call", [{"to": to, "data": data}, block if isinstance(block, str) else hex(block)]


def _many(c: Chain, calls: list, block: int) -> tuple[str, list]:
    """Multicall3.tryAggregate(false, calls)"""
    w = lambda n: f"{n:064x}"
    heads, tails, at = "", "", 32 * len(calls)
    for _, (q, _b) in calls:
        d = q["data"][2:]
        body = _pad(q["to"]) + w(64) + w(len(d) // 2) + d.ljust(-(-len(d) // 64) * 64, "0")
        heads, tails, at = heads + w(at), tails + body, at + len(body) // 2
    return _call(c.multicall, "0xbce38bd7" + w(0) + w(64) + w(len(calls)) + heads + tails, block)


def _unpack(got: str | None, n: int) -> list[str | None]:
    if not got:
        return [None] * n                                # the multicall itself did not exist yet
    out, num = [], lambda at: int(got[2 + 2 * at:2 + 2 * at + 64], 16)
    for i in range(n):
        at = 64 + num(64 + 32 * i)
        size = num(at + 64)
        out.append("0x" + got[2 + 2 * (at + 96):2 + 2 * (at + 96 + size)] if num(at) and size else None)
    return out


def _slot(c: Chain, pool: str, block: int | str = "latest") -> tuple[str, list]:
    return _call(c.view, "0xc815641c" + pool[2:], block) if len(pool) == 66 else _call(pool, "0x3850c7bd", block)


def _pad(a: str) -> str:
    return a[2:].lower().rjust(64, "0")


def coin_of(c: Chain, k: dict) -> str | None:
    """What a trade is counted per: the token that is not money. A pool of two money tokens is its own coin."""
    a, b = c.rank(k["token0"]), c.rank(k["token1"])
    if not a and not b:
        return None
    base = k["token1"] if a > b else k["token0"]
    return k["pool"] if c.rank(base) else base


def _native(c: Chain, slots: list) -> float | None:
    """Dollar price of the native coin, from pools that must agree. A wrong price is worse than none."""
    seen = []
    for tick in (word(x, 1, 24, True) for x in slots):
        if tick is not None:
            p = 1.0001 ** abs(tick) / 1e12               # a dollar has 12 decimals less, whichever side it is on
            seen.append(1 / p if abs(tick) and p > 0 else 0)
    seen = sorted(p for p in seen if 0.5 < p < 1e6)
    for a, b in zip(seen, seen[1:]):
        if b / a <= 1.03:
            return (a + b) / 2
    return None


def _hints(c: Chain, wallet: str, lo: int, head: int) -> dict[int, list[str]] | None:
    """{block: transactions} with a token transfer of this wallet: most of its trades, found in one question."""
    if not c.wide_logs:
        return None
    me = "0x" + _pad(wallet)
    got = batch(c, [("eth_getLogs", [{"fromBlock": hex(lo + 1), "toBlock": hex(head), "topics": t}]) for t in ([TRANSFER, None, me], [TRANSFER, me])])
    out: dict[int, list[str]] = {}
    for x in (x for logs in got for x in logs):
        out.setdefault(int(x["blockNumber"], 16), []).append(x["transactionHash"])
    return out


def sent_blocks(c: Chain, wallet: str, lo: int, nonce: int, head: int, head_nonce: int, hints: dict | None = None) -> list[int]:
    known = sorted({q for b in hints or () for q in (b - 1, b) if lo < q < head})
    counts = [int(x, 16) for x in batch(c, [("eth_getTransactionCount", [wallet, hex(b)]) for b in known])]
    line = [(lo, nonce), *zip(known, counts), (head, head_nonce)]
    found, todo = [], [(p, n, q, m) for (p, n), (q, m) in zip(line, line[1:]) if m > n]
    while todo:
        ask = []
        for g in todo:
            if g[2] - g[0] <= 1:
                found.append(g[2])
            else:
                ask.append((g, sorted({g[0] + (g[2] - g[0]) * i // 4 for i in (1, 2, 3)} - {g[0], g[2]})))
        got = iter(batch(c, [("eth_getTransactionCount", [wallet, hex(b)]) for _, at in ask for b in at]))
        todo = []
        for (lo, a, hi, b), at in ask:
            p, n = lo, a
            for q, m in [*((x, int(next(got), 16)) for x in at), (hi, b)]:
                if m > n:
                    todo.append((p, n, q, m))
                p, n = q, m
    return sorted(found)


def sync(chain: str, wallet: str, book: dict | None, save) -> dict:
    """Bring `book` up to date; `save(book)` runs after every part, so a stop does not start over."""
    c, wallet = CHAINS[chain], wallet.lower()
    p = book if book and book.get("v") == 1 else {**EMPTY, "txs": [], "nft": {}, "meta": {}}
    head = int(batch(c, [("eth_blockNumber", [])])[0], 16) - 3            # a second node may lag a little
    head_nonce = int(batch(c, [("eth_getTransactionCount", [wallet, hex(head)])])[0], 16)
    hints = _hints(c, wallet, p["block"], head) if head_nonce > p["nonce"] else None
    blocks = sent_blocks(c, wallet, p["block"], p["nonce"], head, head_nonce, hints) if head_nonce > p["nonce"] else []
    for i in range(0, len(blocks), 60):
        part = blocks[i:i + 60]
        _read(c, wallet, p, part, hints)
        p["block"] = part[-1]
        p["nonce"] = int(batch(c, [("eth_getTransactionCount", [wallet, hex(part[-1])])])[0], 16)
        save(p)
    p["block"], p["at"] = max(p["block"], head), time.time()
    save(p)
    return p


def _flows(c: Chain, wallet: str, r: dict) -> dict:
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
        elif a == c.pm and top[0] == MODIFY and top[2][-40:] == c.npm4[2:]:
            k = f"v4:{word(d, 3)}"
            t["liq"][k] = t["liq"].get(k, 0) + word(d, 2, 256, True)
            t["pool"][k] = top[1]
        elif a in c.npm3 and top[0] in (INCREASE, DECREASE):
            k = f"{a}:{int(top[1], 16)}"
            t["liq"][k] = t["liq"].get(k, 0) + word(d) * (1 if top[0] == INCREASE else -1)
    return t


def _read(c: Chain, wallet: str, p: dict, blocks: list[int], hints: dict | None = None) -> None:
    me = "0x" + _pad(wallet)
    if hints is None:
        raw = batch(c, [("eth_getLogs", [{"fromBlock": hex(b), "toBlock": hex(b), "topics": t}]) for b in blocks for t in ([TRANSFER, None, me], [TRANSFER, me])])
        hints = {b: [x["transactionHash"] for x in raw[2 * i] + raw[2 * i + 1]] for i, b in enumerate(blocks)}
    held = batch(c, [("eth_getBalance", [wallet, hex(q)]) for b in blocks for q in (b - 1, b)])
    at = [{"b": b, "hashes": list(dict.fromkeys(hints.get(b) or [])), "eth": int(held[2 * i + 1], 16) - int(held[2 * i], 16)} for i, b in enumerate(blocks)]
    quiet = [x for x in at if not x["hashes"] and abs(x["eth"]) > 10 ** 14]          # an ETH-only step leaves no Transfer log
    for x, blk in zip(quiet, batch(c, [("eth_getBlockByNumber", [hex(x["b"]), True]) for x in quiet])):
        x["hashes"] = [t["hash"] for t in blk["transactions"] if str(t["from"]).lower() == wallet]
    asked = [(x, h) for x in at for h in x["hashes"]]
    txs = []
    for (x, _), r in zip(asked, batch(c, [("eth_getTransactionReceipt", [h]) for _, h in asked])):
        if str(r["from"]).lower() == wallet and r["status"] == "0x1":                 # someone else's transfer to us is not a trade
            txs.append({"b": x["b"], **_flows(c, wallet, r)})
    for x in at:                                                                      # ETH that moved in this block, gas put back
        mine = [t for t in txs if t["b"] == x["b"]]
        moved = x["eth"] + sum(t["gas"] for t in mine)
        if mine and abs(moved) > 10 ** 12:
            target = mine[0] if len(mine) == 1 else next((t for t in mine if not set(t["flow"]) & set(c.stables)), mine[0])
            target["flow"][ZERO] = target["flow"].get(ZERO, 0) + moved
    _pools(c, p, txs)
    jobs = []
    for t in txs:
        coins = {coin_of(c, p["nft"][k]) if k in p["nft"] else None for k in t["liq"]} | {a for a, v in t["flow"].items() if v and not c.rank(a)}
        if not coins:
            continue                                                                  # money in, money out, a wrap: no trade
        if len(coins) > 1 or None in coins:
            p["skipped"] += 1
            continue
        t["coin"] = coins.pop()
        t["k"] = next((p["nft"][k] for k in t["liq"]), None) or next((x for x in reversed(list(p["nft"].values())) if coin_of(c, x) == t["coin"]), None)
        jobs.append(t)
    _tokens(c, p, {a for t in jobs for a in ([t["k"]["token0"], t["k"]["token1"]] if t["k"] else [t["coin"]])})
    # Time and prices of that block, one question per transaction.
    facts = batch(c, [_many(c, [_call(c.multicall, "0x0f28c97d"), *(_slot(c, x) for x in c.price_pools), _slot(c, t["k"]["pool"] if t["k"] else c.price_pools[0])], t["b"]) for t in jobs],
                  revert_ok=True)
    for t, got in zip(jobs, facts):
        when, *prices, slot = _unpack(got, len(c.price_pools) + 2)
        eth, coin = _native(c, prices), t["coin"]
        ether = t["flow"].get(ZERO, 0) + t["flow"].get(c.wrapped, 0)
        if when is None or ether and not eth:
            p["skipped"] += 1
            continue
        gas = t["gas"] / 1e18 * (eth or 0)
        p["txs"].append({"h": t["h"], "t": word(when), "coin": coin, "cash": sum(v for a, v in t["flow"].items() if a in c.stables) / 1e6 + ether / 1e18 * (eth or 0) - gas,
                         "tok": t["flow"].get(coin, 0) / 10 ** p["meta"].get(coin, {}).get("dec", 0), "px": _price(c, p, t["k"], slot, eth) if t["k"] else None,
                         "liq": {k: str(v) for k, v in t["liq"].items() if v}})


def _price(c: Chain, p: dict, k: dict, slot: str | None, eth: float | None) -> float | None:
    """Dollar price of the coin in that block."""
    tick, zero_is_quote = word(slot, 1, 24, True), c.rank(k["token0"]) > c.rank(k["token1"])
    quote, base = (k["token0"], k["token1"]) if zero_is_quote else (k["token1"], k["token0"])
    m0, m1 = p["meta"].get(k["token0"]), p["meta"].get(k["token1"])
    unit = 1.0 if quote in c.stables else eth
    if tick is None or not m0 or not m1 or not unit or c.rank(base):
        return None
    per = 1.0001 ** tick * 10 ** (m0["dec"] - m1["dec"])
    return (1 / per if zero_is_quote else per) * unit


def _pools(c: Chain, p: dict, txs: list[dict]) -> None:
    """Which pool each new NFT belongs to."""
    new = {k: t for t in txs for k in t["liq"] if k not in p["nft"]}
    v4, v3 = [k for k in new if k.startswith("v4:")], [k for k in new if not k.startswith("v4:")]
    keys = batch(c, [_call(c.npm4, "0x86b6be7d" + new[k]["pool"][k][2:52].ljust(64, "0")) for k in v4], revert_ok=True)
    for k, h in zip(v4, keys):
        if h:
            p["nft"][k] = {"pool": new[k]["pool"][k], "token0": addr(h), "token1": addr(h, 1)}
    # A closed v3 NFT may be burned: ask in its own block, and one block earlier.
    pos = batch(c, [_call(k[:42], "0x99fbab88" + f"{int(k[43:]):064x}", new[k]["b"] - back) for k in v3 for back in (0, 1)], revert_ok=True)
    seen = [(k, h) for i, k in enumerate(v3) if (h := pos[2 * i] or pos[2 * i + 1])]
    pools = batch(c, [_call(c.npm3[k[:42]][0], c.npm3[k[:42]][1] + h[2 + 128:2 + 320]) for k, h in seen], revert_ok=True)
    for (k, h), got in zip(seen, pools):
        if got:
            p["nft"][k] = {"pool": addr(got), "token0": addr(h, 2), "token1": addr(h, 3)}


def _tokens(c: Chain, p: dict, tokens: set[str]) -> None:
    for a in tokens & set(c.quotes):
        p["meta"].setdefault(a, {"sym": c.quotes[a][0], "dec": c.quotes[a][1]})
    new = sorted(a for a in tokens - set(p["meta"]) if len(a) == 42)
    got = batch(c, [_call(a, sel) for a in new for sel in ("0x313ce567", "0x95d89b41")], revert_ok=True)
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


def closed_rows(chain: str, p: dict) -> list[dict]:
    """Closed trades in the shape of the journal."""
    return [{"ts": t["closedAt"], "chain": chain, "symbol": t["symbol"], "pool": t["pool"], "how": "close", "depositUsd": round(t["spent"], 2),
             "pnlUsd": round(t["cash"], 4), "pnlPct": round(t["cash"] / t["spent"] * 100, 3), "heldHours": round((t["closedAt"] - t["openedAt"]) / 3600, 2)}
            for t in trades(p) if t["closedAt"] and t["spent"] > 0]

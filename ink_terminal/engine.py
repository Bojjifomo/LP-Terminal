"""Ink (57073) and X Layer (196) engine: pool scan, search, portfolio, wallet tokens and trades through executor/ink.mjs."""
from __future__ import annotations

import concurrent.futures
import json
import os
import re
import threading
import time
import urllib.parse
from datetime import datetime
from pathlib import Path

from lp_terminal.adapters.base import http_json, mark_clones, ping_payload, rank_ping, run_node
from lp_terminal.adapters.evm.adapter import EvmAdapter
from lp_terminal.cli import DATA, load_env, practice_mode
from lp_terminal.core import filters

from . import chain

EXEC_DIR = Path(__file__).resolve().parent / "executor"
ETHERS = Path(__file__).resolve().parents[1] / "lp_terminal" / "executors" / "evm" / "node_modules" / "ethers"
CHAIN, META = chain.CHAIN, chain.META
NAME, NATIVE, KEY, KEEP = META["name"], META["nativeSymbol"], META["envKey"], META["gasReserve"]
GECKO_NET, DEX_NET = META["gecko"], META["dexscreener"]
GECKO = f"https://api.geckoterminal.com/api/v2/networks/{GECKO_NET}"
WINDOWS = (("5m", "m5"), ("1h", "h1"), ("6h", "h6"), ("24h", "h24"))
_lock = threading.RLock()
_scan_lock = threading.Lock()
_PAGES: dict[str, tuple[float, list]] = {}      # last good answer per GeckoTerminal page: a 429 must not empty the list
_PAGE_TTL = 360                                 # the free quota is shared with BNB, Solana and the TA candles


def offline() -> bool:
    return any(os.environ.get(k, "").strip().lower() in ("1", "true", "yes") for k in ("LP_OFFLINE_TEST", "LP_OFFLINE"))


def unsent(message: str) -> dict:
    return {"ok": False, "error": message, "stage": "prepare", "sent": False, "retryable": True}


def _load(name: str, default):
    try:
        got = json.loads((DATA / CHAIN / name).read_text(encoding="utf-8"))
        return got if isinstance(got, type(default)) else default
    except Exception:
        return default


def _save(name: str, obj) -> None:
    path = DATA / CHAIN / name
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp = path.with_suffix(".tmp")
        tmp.write_text(json.dumps(obj), encoding="utf-8")
        tmp.replace(path)
    except OSError:
        pass


def _num(v) -> float:
    try:
        return float(v or 0)
    except (TypeError, ValueError):
        return 0.0


# --------------------------------------------------------------- pool scan ----
def _rows_gecko(item: dict) -> dict | None:
    a, rel = item.get("attributes") or {}, item.get("relationships") or {}
    side = lambda k: str(((rel.get(k) or {}).get("data") or {}).get("id") or "").lower().replace(GECKO_NET + "_", "")
    pool = str(a.get("address") or "").lower()
    if not re.fullmatch(r"0x(?:[0-9a-f]{40}|[0-9a-f]{64})", pool):
        return None
    names = [x.strip() for x in re.sub(r"\s+\d+(?:\.\d+)?%$", "", str(a.get("name") or "")).split("/")]
    created = None
    try:
        created = datetime.fromisoformat(str(a["pool_created_at"]).replace("Z", "+00:00")).timestamp()
    except (KeyError, ValueError):
        pass
    vol, tx, chg = a.get("volume_usd") or {}, a.get("transactions") or {}, a.get("price_change_percentage") or {}
    return {"pool": pool, "src": side("base_token"), "alt": side("quote_token"), "srcSymbol": names[0] or "?", "altSymbol": names[-1] or "?",
            "srcUsd": _num(a.get("base_token_price_usd")), "altUsd": _num(a.get("quote_token_price_usd")), "createdAt": created,
            "tvlUsd": _num(a.get("reserve_in_usd")) or None, "srcCap": _num(a.get("market_cap_usd") or a.get("fdv_usd")) or None,
            "vol": {w: _num(vol.get(k)) for w, k in WINDOWS}, "chg": {w: (_num(chg[k]) if chg.get(k) not in (None, "") else None) for w, k in WINDOWS},
            "txns": {k: {"buys": int((tx.get(k) or {}).get("buys") or 0), "sells": int((tx.get(k) or {}).get("sells") or 0)} for k in ("h1", "h24")}}


def _rows_dex(p: dict) -> dict | None:
    b, q = p.get("baseToken") or {}, p.get("quoteToken") or {}
    usd, native = _num(p.get("priceUsd")), _num(p.get("priceNative"))
    pool = str(p.get("pairAddress") or "").lower()
    if not re.fullmatch(r"0x(?:[0-9a-f]{40}|[0-9a-f]{64})", pool):
        return None
    vol, tx, chg = p.get("volume") or {}, p.get("txns") or {}, p.get("priceChange") or {}
    return {"pool": pool, "src": str(b.get("address") or "").lower(), "alt": str(q.get("address") or "").lower(), "srcSymbol": b.get("symbol") or "?", "altSymbol": q.get("symbol") or "?",
            "srcUsd": usd, "altUsd": usd / native if native else 0.0, "createdAt": _num(p.get("pairCreatedAt")) / 1000 or None,
            "tvlUsd": _num((p.get("liquidity") or {}).get("usd")) or None, "srcCap": _num(p.get("marketCap") or p.get("fdv")) or None,
            "vol": {w: _num(vol.get(k)) for w, k in WINDOWS}, "chg": {w: (_num(chg[k]) if chg.get(k) is not None else None) for w, k in WINDOWS},
            "txns": {k: {"buys": int((tx.get(k) or {}).get("buys") or 0), "sells": int((tx.get(k) or {}).get("sells") or 0)} for k in ("h1", "h24")}}


def _gecko(path: str) -> list[dict]:
    at, items = _PAGES.get(path, (0.0, []))
    if time.time() - at > _PAGE_TTL:
        for pause in (1, 9) if META.get("geckoOnly") else (0,):      # with no second source, wait out a 429 once
            time.sleep(pause)
            try:
                data = http_json(f"{GECKO}/{path}", timeout=12)
                items = (data.get("data") if isinstance(data, dict) else None) or items
                _PAGES[path] = (time.time(), items)
                break
            except Exception:
                pass
    return [r for r in map(_rows_gecko, items) if r]


def _dex(token: str) -> list[dict]:
    """Every pool of one token."""
    if META.get("geckoOnly"):
        return _gecko(f"tokens/{token}/pools?page=1")
    try:
        got = http_json(f"https://api.dexscreener.com/token-pairs/v1/{DEX_NET}/{token}", timeout=12)
    except Exception:
        return []
    return [r for r in map(_rows_dex, got if isinstance(got, list) else []) if r]


def _finish(raw: list[dict], cfg: dict, now: float) -> list[dict]:
    """Raw market rows + on-chain facts -> rows in the shape every other chain uses."""
    with _scan_lock:
        static = _load("pools_static.json", {})
        rows = chain.enrich(raw, static)
        _save("pools_static.json", static)
    want = {x.strip() for x in str((cfg.get("universe") or {}).get("quotes") or "").upper().split("+") if x.strip()}
    out = []
    for r in rows:
        if want and r["quoteSymbol"].upper() not in want:
            continue
        # The feed may list the pair the other way round. Its price, change and buy/sell side then belong to the quote.
        same = r.pop("src") == r["token"]
        src_usd, alt_usd, src_cap = r.pop("srcUsd"), r.pop("altUsd"), r.pop("srcCap")
        names = (r.pop("srcSymbol"), r.pop("altSymbol"))
        r.pop("alt")
        r.setdefault("symbol", names[0] if same else names[1])
        r["priceUsd"] = (src_usd if same else alt_usd) or None
        r["quoteUsd"] = 1.0 if r["quote"] in chain.STABLES else (alt_usd if same else src_usd) or None
        if not same:
            r["chg"] = {k: None for k in r["chg"]}
            r["txns"] = {k: {"buys": v["sells"], "sells": v["buys"]} for k, v in r["txns"].items()}
        supply = r.pop("supply")
        r["mcapUsd"] = (src_cap if same else None) or (supply * r["priceUsd"] if supply and r["priceUsd"] else None)
        tvl, fee, vol, created = r["tvlUsd"], r["lpFeePct"] / 100, r["vol"], r.pop("createdAt")
        r["fees"] = {w: v * fee for w, v in vol.items()}
        per_day = {"5m": 288, "1h": 24, "6h": 4, "24h": 1}
        r["feePctDay"] = {w: (r["fees"][w] / tvl * 100 * per_day[w] if tvl else None) for w in vol}
        r["swaps"] = {"1h": sum(r["txns"]["h1"].values())}
        r["ageHours"] = max(0.0, (now - created) / 3600) if created else None
        r.update(chain=CHAIN, url=META["poolUrl"] + r["pool"])
        out.append(r)
    mark_clones(out)
    size = filters.planned_size_usd(cfg)
    for r in out:
        r["verdict"] = filters.evaluate(r, cfg, now, size_usd=size)
        if r["lpBlocked"]:
            text = "hook pool ini ikut campur waktu LP masuk/keluar, jadi nggak dibuka dari sini"
            v = r["verdict"]
            v.update(level="SKIP", gatesFailed=[text, *v["gatesFailed"]], reasons=[{"ok": False, "text": text}, *[x for x in v["reasons"] if not x["ok"]]])
    return out


def pools(cfg: dict, force: bool = False) -> dict | None:
    if offline():
        return None
    now = time.time()
    pages = [p if p.startswith("trending") else p + "&sort=h24_volume_usd_desc" for p in META["geckoPages"]]
    raw: dict[str, dict] = {}
    with concurrent.futures.ThreadPoolExecutor(max_workers=4) as ex:
        dex = [] if META.get("geckoOnly") else [ex.submit(_dex, t) for t in chain.QUOTES]
        extra = [r for path in pages for r in _gecko(path)]      # one page at a time: bursts get a 429
        for f in dex:
            for r in f.result():
                raw.setdefault(r["pool"], r)
    for r in extra:                              # DexScreener is fresher; it lacks TVL, age or market cap for some pools
        have = raw.get(r["pool"])
        if not have or not have["tvlUsd"]:
            raw[r["pool"]] = r
            continue
        have["createdAt"] = have["createdAt"] or r["createdAt"]
        if have["src"] == r["src"]:
            have["srcCap"] = have["srcCap"] or r["srcCap"]
    if not raw:
        raise RuntimeError(f"Data pool {NAME} belum kebaca ({'GeckoTerminal' if META.get('geckoOnly') else 'GeckoTerminal dan DexScreener'} nggak menjawab).")
    rows = _finish(list(raw.values()), cfg, now)
    ping = rank_ping(rows, cfg)
    rows.sort(key=lambda r: (r["feePctDay"].get("1h") or -1), reverse=True)
    _remember_tokens(rows)
    eth = next((r["priceUsd"] for r in sorted(rows, key=lambda r: -(r["tvlUsd"] or 0)) if r["symbol"] in ("W" + NATIVE, NATIVE) and r["priceUsd"]), None)
    return {"chain": CHAIN, "t": now, "rows": rows[: int((cfg.get("scan") or {}).get("maxPools") or 200)], "ping": ping_payload(ping, cfg), "pingCfg": cfg["ping"],
            "sizeUsd": filters.planned_size_usd(cfg), "maxPositionUsd": filters.max_position_usd(cfg), "ethUsd": eth,
            "index": {"pools": len(rows), "poolsV4": sum(r["dex"] == "v4" for r in rows), "poolsV3": sum(r["dex"] != "v4" for r in rows),
                      "coverageHours": 24.0, "swaps": sum(r["swaps"]["1h"] for r in rows)}}


def search(term: str, cached: list[dict], cfg: dict) -> list[dict]:
    low = term.lower().strip()
    hit = [r for r in cached if not low or low in f"{r.get('symbol')} {r.get('token')} {r.get('pool')}".lower()]
    if not low or offline() or (len(hit) >= 3 and not low.startswith("0x")):
        return hit[:50]
    raw: dict[str, dict] = {}
    try:
        if re.fullmatch(r"0x[0-9a-f]{40}", low):
            for r in _dex(low):
                raw[r["pool"]] = r
        j = http_json(f"https://api.geckoterminal.com/api/v2/search/pools?query={urllib.parse.quote(term.strip())}&network={GECKO_NET}&page=1", timeout=10)
        for item in (j.get("data") if isinstance(j, dict) else None) or []:
            r = _rows_gecko(item)
            if r:
                raw.setdefault(r["pool"], r)
    except Exception:
        pass
    seen = {r["pool"] for r in hit}
    new = [r for r in raw.values() if r["pool"] not in seen]
    try:
        hit += _finish(new, cfg, time.time()) if new else []
    except RuntimeError:
        pass                                     # the RPC is down: keep what the cache had
    return hit[:50]


# --------------------------------------------------------------- portfolio ----
def _remember_tokens(rows: list[dict]) -> None:
    """Tokens the wallet may hold, for Swap and Cleanup."""
    with _lock:
        seen = _load("tokens_seen.json", {})
        for r in rows:
            if r.get("token") and r["token"] not in chain.QUOTES:
                seen[r["token"]] = {"symbol": r.get("symbol"), "decimals": r.get("decimals") or (seen.get(r["token"]) or {}).get("decimals"), "priceUsd": r.get("priceUsd"),
                                    "pool": r["pool"], "t": time.time(), "held": bool(r.get("positions")) or bool((seen.get(r["token"]) or {}).get("held"))}
        keep = sorted(seen.items(), key=lambda kv: (kv[1].get("held", False), kv[1].get("t", 0)), reverse=True)[:600]
        _save("tokens_seen.json", dict(keep))


def _record_claim(dex: str, ids: list, usd: float | None) -> None:
    if not usd or not ids:
        return
    with _lock:
        meta = _load("positions_meta.json", {})
        for i in map(str, ids):
            m = meta.setdefault(f"{dex}:{i}", {"openedAt": time.time()})
            m["claimedUsd"] = round(_num(m.get("claimedUsd")) + usd / len(ids), 4)
        _save("positions_meta.json", meta)


_REWARD_PX: dict[str, tuple[float, float]] = {}


def _reward_price(token: str) -> float:
    """Dollar price of a gauge reward token from its deepest pool, kept ten minutes. 0 when nobody trades it."""
    got = _REWARD_PX.get(token)
    if got and time.time() - got[0] < 600:
        return got[1]
    try:
        pairs = [p for p in http_json(f"https://api.dexscreener.com/token-pairs/v1/{DEX_NET}/{token}", timeout=8) if str((p.get("baseToken") or {}).get("address") or "").lower() == token]
        best = max(pairs, key=lambda p: _num((p.get("liquidity") or {}).get("usd")), default={})
        px = _num(best.get("priceUsd"))
    except Exception:
        return got[1] if got else 0.0
    _REWARD_PX[token] = (time.time(), px)
    return px


def _price_rewards(res: dict) -> None:
    """Staked Aerodrome and Velodrome positions earn a reward token instead of swap fees: count it with the fees."""
    for r in res.get("rows") or []:
        for w in r.get("rewards") or []:
            w["priceUsd"] = _reward_price(w["token"])
            w["usd"] = round(w["amount"] * w["priceUsd"], 2)
            if not w["priceUsd"]:
                res.setdefault("warnings", []).append(f"Harga reward {w['symbol']} belum ketemu, jadi belum dihitung")
        if r.get("rewards"):
            r["rewardUsd"] = round(sum(w["usd"] for w in r["rewards"]), 2)
            r["feesUsd"] = round(r["feesUsd"] + r["rewardUsd"], 2)


def with_history(res: dict) -> dict:
    """Deposit, claimed fees, PnL and age. A position first seen here starts at its current value."""
    now, dirty = time.time(), False
    with _lock:
        meta = _load("positions_meta.json", {})
        for r in res.get("rows") or []:
            dep = claimed = 0.0
            opened, kind = now, None
            for p in r["positions"]:
                k = f"{r['dex']}:{p['tokenId']}"
                m = meta.get(k)
                if m is None or m.get("depositUsd") is None:
                    m = meta[k] = {"openedAt": now, **(m or {}), "depositUsd": p["valueUsd"]}
                    dirty = True
                dep, claimed, opened = dep + _num(m["depositUsd"]), claimed + _num(m.get("claimedUsd")), min(opened, m.get("openedAt") or now)
                kind = m.get("kind") if m.get("kind") in ("ask", "tight") else kind
            pnl = r["valueUsd"] + r["feesUsd"] + claimed - dep
            r.update(depositUsd=round(dep, 2), claimedUsd=round(claimed, 2), pnlUsd=round(pnl, 2), pnlPct=round(pnl / dep * 100, 2) if dep else 0.0,
                     heldHours=round((now - opened) / 3600, 2), kind=kind or r["kind"])
        if dirty:
            _save("positions_meta.json", meta)
    for k in ("valueUsd", "feesUsd", "depositUsd", "pnlUsd"):
        res[k] = round(sum(_num(r.get(k)) for r in res.get("rows") or []), 2)
    res["netUsd"] = res["valueUsd"]
    return res


def portfolio(wallet: str) -> dict | None:
    if offline() or not wallet:
        return None
    ids = _load("v4_positions.json", {})
    known = ids.get(wallet.lower()) or []
    res = run_ink(["--action", "portfolio", "--owner", wallet, *(["--v4-ids", ",".join(known)] if known else [])], timeout=90)
    if not res.get("ok"):
        if res.get("status") == "confirmation_unknown":          # the runner's words for a trade; this was only a read
            raise RuntimeError(f"RPC {NAME} kelamaan jawab. Portfolio belum kebaca, coba refresh.")
        raise RuntimeError(res.get("error") or f"Portfolio {NAME} gagal dibaca")
    with _lock:
        ids = _load("v4_positions.json", {})
        # An unfinished walk keeps the ids it knew. A finished one is the whole truth.
        old = [] if not res.get("partial") else ids.get(wallet.lower()) or []
        ids[wallet.lower()] = sorted({*old, *map(str, res.pop("v4TokenIds", []))}, key=int)
        _save("v4_positions.json", ids)
    _remember_tokens(res["rows"])
    _save_keys(res["rows"])
    b, eth = res["balances"], res["ethUsd"]
    res["walletUsd"] = round(b["usdc"] + (b["hype"] + b["whype"]) * eth, 2)
    res["t"] = time.time()
    _price_rewards(res)
    return with_history(res)


def _save_keys(rows: list[dict]) -> None:
    """Keep the v4 key of a held pool, so it can be closed even when it left the scan list."""
    held = {r["pool"]: r.pop("v4Key") for r in rows if "v4Key" in r}
    held = {p: k for p, k in held.items() if k}
    if held:
        with _lock:
            _save("v4_keys.json", {**_load("v4_keys.json", {}), **held})


def _key_args(pool: str) -> list[str]:
    if len(pool) != 66:
        return []
    key = ((_load("pools_static.json", {}).get("pools") or {}).get(pool) or {}).get("key") or _load("v4_keys.json", {}).get(pool)
    return ["--key", json.dumps(key)] if key else []


def _base_of(pool: str) -> str:
    p = (_load("pools_static.json", {}).get("pools") or {}).get(pool) or {}
    pair = chain.orient(p["t0"], p["t1"]) if p.get("t0") else None
    return pair[0] if pair else ""


def _route_args(tokens: list[str]) -> list[str]:
    """Pools a token can be sold through, for the chain where the executor finds the route itself. Every one is checked there again."""
    if META["contracts"].get("kyberSlug"):
        return []
    tokens = [t for t in tokens if t and t not in chain.QUOTES]
    static, seen, out = _load("pools_static.json", {}), _load("tokens_seen.json", {}), {}
    for t in tokens:
        known = lambda: [p for p, x in (static.get("pools") or {}).items() if x.get("dex") and t in (x["t0"], x["t1"])]
        if not known():                          # a pasted address: ask where it trades, once
            try:
                chain.enrich(_dex(t), static)
                _save("pools_static.json", static)
            except Exception:
                pass
        best = (seen.get(t) or {}).get("pool")
        for p in sorted(known(), key=lambda p: p != best)[:8]:
            x = static["pools"][p]
            out[p] = {"pool": p, "key": x.get("key") or {"currency0": x["t0"], "currency1": x["t1"], "fee": round((x.get("fee") or 0) * 10_000), "tickSpacing": x["ts"], "hooks": chain.ZERO}}
    return ["--pools", json.dumps(list(out.values()))] if out else []


# ------------------------------------------------------------------ trades ----
def run_ink(args: list[str], timeout: int = 300, on_step=None) -> dict:
    load_env(reload=True)
    if not ETHERS.exists():
        return unsent("Dependensi ethers belum terpasang. Buka ulang lewat Buka LP Terminal.command.")
    return run_node(["node", str(EXEC_DIR / "ink.mjs"), *([] if CHAIN == "ink" else ["--chain", CHAIN]), *args], EXEC_DIR, timeout=timeout, on_step=on_step)


def plan(body: dict, cfg: dict) -> dict:
    if offline():
        return {"ok": False, "error": f"engine {CHAIN} offline"}
    pool = str(body["pool"]).lower()
    return run_ink(["--action", "plan", "--pool", pool, "--usd", str(float(body["usd"])), *_ladder_args(body, cfg), *_key_args(pool)], timeout=60)


def _ladder_args(body: dict, cfg: dict) -> list[str]:
    pos = cfg["position"]
    top = body.get("top") if body.get("top") is not None else pos["rangeTopPct"]
    return ["--slices", str(int(body.get("slices") or pos["ladderSlices"])), "--top", str(abs(float(top or 0))),
            "--bottom", str(abs(float(body.get("bottom") or pos["rangeBottomPct"])))]


def _resolve(body: dict, owner: str) -> tuple[str, list[str]]:
    pool, ids, gid = str(body.get("pool") or "").lower(), [str(x) for x in body.get("ids") or [] if x], str(body.get("id") or "")
    if (not pool or not ids) and owner and (gid or pool):
        rows = (portfolio(owner) or {}).get("rows") or []
        row = next((r for r in rows if (r["id"] == gid if gid else r["pool"] == pool)), None)
        if row:
            pool, ids = row["pool"], [p["tokenId"] for p in row["positions"]]
    return pool, ids


def execute(action: str, body: dict, wallet: str, cfg: dict, on_step=None) -> dict:
    if offline():
        return {"ok": True, "dryRun": True, "practice": True, "chain": CHAIN, "action": action, "note": "offline practice"}
    load_env(reload=True)
    practice = practice_mode()
    if not practice and not (os.environ.get(KEY) or "").strip():
        return unsent(f"{KEY} belum diisi di .env.")
    owner = wallet or os.environ.get(META["envWallet"], "").strip()
    trade = cfg["trade"]
    extra = ["--dry-run", "--owner", owner or "0x" + "0" * 39 + "1"] if practice else []
    limits = ["--slippage", str(float(body.get("slippage") or trade.get("slippagePct", 1))), "--maxloss", str(float(body.get("maxloss") or trade["maxLossPct"]))]
    if action == "swap":
        token = str(body.get("token") or "").strip().lower()
        amount = ["--raw", str(body["_raw"])] if body.get("_raw") else ["--pct", f"{float(body.get('pct') or 100):g}"]
        return run_ink(["--action", "swap", "--token", token, *amount, *limits, *_route_args([token]), *extra], on_step=on_step)
    if action == "cleanup":
        floor = float(body.get("minusd") or 1)
        toks = [{"token": t["token"], "symbol": t["symbol"]} for t in wallet_tokens(owner) if t["valueUsd"] >= floor]
        if not toks:
            return {"ok": True, "noop": True, "sent": False, "dryRun": practice, "sold": [], "note": "Nggak ada sisa token yang nilainya cukup."}
        return run_ink(["--action", "cleanup", "--tokens", json.dumps(toks), *limits, *_route_args([t["token"] for t in toks]), *extra], timeout=600, on_step=on_step)
    if action in ("open", "tight-open"):
        pool, usd = str(body["pool"]).lower(), float(body["usd"])
        shape = _ladder_args(body, cfg) if action == "open" else ["--width", str(float(body.get("widthPct") or 2))]
        res = run_ink(["--action", action, "--pool", pool, "--usd", str(usd), *shape, *_key_args(pool), *extra], timeout=600, on_step=on_step)
        return _opened(res, owner, usd, "ladder" if action == "open" else "tight")
    if action in ("close", "claim", "closeswap", "reenter", "flip"):
        try:
            pool, ids = _resolve(body, owner)
        except RuntimeError as exc:
            return unsent(str(exc))
        if not pool or not ids:
            return unsent(f"Posisi {NAME} nggak ketemu. Refresh portfolio dulu.")
        to = "bid" if body.get("to") == "bid" else "ask"
        args = ["--action", action, "--pool", pool, "--ids", ",".join(ids), *(["--to", to] if action == "flip" else []), *limits, *_key_args(pool), *_route_args([_base_of(pool)] if action in ("closeswap", "reenter") else []), *extra]
        res = run_ink(args, timeout=600, on_step=on_step)
        if action == "claim" and res.get("ok") and not res.get("dryRun"):
            res["claimedUsd"] = round(_num(res.get("claimedUsd")) + sum(int(w["raw"]) / 1e18 * _reward_price(w["token"]) for w in res.get("rewards") or []), 2)
            _record_claim(_dex_key(res), ids, res.get("claimedUsd"))
        return _opened(res, owner, None, "ask" if action == "flip" and to == "ask" else "ladder") if action in ("reenter", "flip") else res
    return unsent(f"Aksi '{action}' belum ada di {NAME}.")


def _dex_key(res: dict) -> str:
    return {"Uniswap v4": "v4", "Uniswap v3": "uni-v3", "Aerodrome Slipstream": "aero-v3", "Velodrome Slipstream": "velo-v3"}.get(str(res.get("dex")), "v4")


def _opened(res: dict, owner: str, usd: float | None, kind: str) -> dict:
    """Bookkeeping after a real open. The trade is already on-chain, so nothing here may turn it into an error."""
    if res.get("dryRun") or not res.get("positions"):
        return res
    try:
        dex, ids = _dex_key(res), [str(x) for x in res["positions"]]
        with _lock:
            meta, dep = _load("positions_meta.json", {}), _num(res.get("depositUsd") or usd)
            for i in ids:
                meta[f"{dex}:{i}"] = {"openedAt": time.time(), "depositUsd": round(dep / len(ids), 4) if dep else None, "kind": kind}
            _save("positions_meta.json", meta)
            if dex == "v4" and owner:
                known = _load("v4_positions.json", {})
                known[owner.lower()] = sorted({*(known.get(owner.lower()) or []), *ids}, key=int)
                _save("v4_positions.json", known)
    except Exception:
        pass
    return res


# ----------------------------------------------------------------- adapter ----
def wallet_tokens(wallet: str) -> list[dict]:
    if offline() or not wallet:
        return []
    with _lock:
        seen = _load("tokens_seen.json", {})
    toks = [t for t in seen if t not in chain.QUOTES]
    pad = wallet.lower().replace("0x", "").rjust(64, "0")
    out = []
    for t, raw in zip(toks, chain.calls([(t, chain.SEL["balanceOf"] + pad) for t in toks])):
        n, info = chain.word(raw) or 0, seen[t]
        if n <= 0 or info.get("decimals") is None:
            continue
        bal, px = n / 10 ** int(info["decimals"]), info.get("priceUsd")
        out.append({"chain": CHAIN, "token": t, "symbol": info.get("symbol") or t[:8], "pool": info.get("pool"), "raw": str(n), "decimals": info["decimals"],
                    "balance": bal, "priceUsd": px, "valueUsd": round(bal * px, 4) if px else 0.0})
    return sorted(out, key=lambda x: -x["valueUsd"])


class InkAdapter(EvmAdapter):
    def balances(self, wallet: str) -> dict:
        """Every quote on its own, so a USDC pool is never judged by the USDT0 balance."""
        if not wallet or offline():
            return {"ok": False, "wallet": wallet, "nativeSymbol": NATIVE, "quoteSymbol": "USDT0"}
        try:
            pad = wallet.lower().replace("0x", "").rjust(64, "0")
            toks = [t for t in chain.QUOTES if t != chain.ZERO]
            raw = chain.calls([(t, chain.SEL["balanceOf"] + pad) for t in toks])
            by = {chain.QUOTES[t][0]: (chain.word(x) or 0) / 10 ** chain.QUOTES[t][1] for t, x in zip(toks, raw)}
            eth = int(chain.rpc("eth_getBalance", [wallet, "latest"]), 16) / 1e18
        except Exception as exc:
            return {"ok": False, "wallet": wallet, "error": str(exc)[:180], "nativeSymbol": NATIVE, "quoteSymbol": "USDT0"}
        stable, weth, spare = by["USDT0"] + by["USDC"] + by["USDG"], by["W" + NATIVE], max(0.0, eth - KEEP)
        return {"ok": True, "wallet": wallet, "native": round(eth, 6), "quote": round(stable, 4), "usdc": round(stable, 4), "hype": eth, "whype": weth, "nativeSymbol": NATIVE,
                "quoteSymbol": "USD stable", "gasReserveHype": KEEP, "byQuote": {**by, NATIVE: spare, "W" + NATIVE: weth + spare}}

    def swap_quote(self, wallet: str, token: str, pct: float, slippage: float) -> dict:
        """Without KyberSwap the executor asks Uniswap's own quoters. Same answer shape, nothing is signed."""
        if META["contracts"].get("kyberSlug"):
            return super().swap_quote(wallet, token, pct, slippage)
        addr = str(token or "").strip().lower()
        if not re.fullmatch(r"0x[0-9a-f]{40}", addr):
            return {"ok": False, "error": "alamat kontrak token 0x… tidak valid"}
        if not wallet or offline():
            return {"ok": False, "error": "saldo token di wallet 0"}
        res = run_ink(["--action", "swap", "--dry-run", "--owner", wallet, "--token", addr, "--pct", f"{float(pct):g}", "--slippage", "1", "--maxloss", "50", *_route_args([addr])], timeout=45)
        if not res.get("ok"):
            return {"ok": False, "error": res.get("error") or "quote gagal"}
        sym = META["swapTo"][1]
        got = int(res["amountOut"]) / 10 ** META["swapTo"][2]
        worst = got * (1 - slippage / 100)
        info = _load("tokens_seen.json", {}).get(addr) or {}
        return {"ok": True, "chain": CHAIN, "token": addr, "amount": int(res["amountIn"]) / 10 ** int(res["decimals"]), "symbol": info.get("symbol"), "quote": sym, "slippagePct": slippage,
                "kyber": {"out": got, "min": worst, "dexes": ["Uniswap " + " → ".join([info.get("symbol") or addr[:8], *(res.get("route") or [])[1:]])], "gasUsd": None}, "outUsd": got, "minUsd": worst, "belowPct": res.get("lossPct")}

    def swap_tokens(self, wallet: str) -> list[dict]:
        return wallet_tokens(wallet)

    def tight_view(self, cfg: dict, width: float = 2.0, target: float = 5.0) -> dict:
        view = super().tight_view(cfg, width, target)
        blocked = {r["pool"] for r in (self._pools_cache or {}).get("data", {}).get("rows") or [] if r.get("lpBlocked")}
        view["rows"] = [r for r in view["rows"] if r["pool"] not in blocked]
        return view

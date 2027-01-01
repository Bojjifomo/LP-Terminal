"""Elysium engine: pool table, positions, depth, trades, the auto rules and leftover tokens.

LP Terminal asks here, and so does the old Elysium page (`elysium_terminal/web.py`)."""
from __future__ import annotations

import json
import os
import sys
import threading
import time
import urllib.parse
from datetime import datetime, timezone

from lp_terminal.core import tight

from . import DATA, activity, auto, chain, depth, feed, groups, journal, kyber, node, pools, portfolio

POOL_TTL = 30
PF_TTL = 25

_lock = threading.Lock()
_cache: dict = {}
STATE: dict = {"ix": None, "book": None}
CFG: dict = {}


def use(cfg: dict) -> None:
    """The settings every read and trade below works with."""
    global CFG
    CFG = cfg


def boot(cfg: dict):
    """Start from these settings: the swap index and the pool table on top of it. The caller starts the index."""
    use(cfg)
    STATE["ix"] = make_index(cfg)
    STATE["book"] = pools.Book(STATE["ix"], cfg)
    return STATE["ix"]


def _now_iso() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def practice_mode() -> bool:
    raw = os.environ.get("ELYSIUM_PRACTICE_MODE")
    if raw is None or not str(raw).strip():
        return True
    return str(raw).strip().lower() in ("1", "true", "yes", "on")


def append(name: str, row: dict) -> None:
    DATA.mkdir(exist_ok=True)
    with open(DATA / name, "a") as f:
        f.write(json.dumps(row, default=str) + "\n")


def notify(text: str) -> None:
    print(text, flush=True)
    token = os.environ.get("ELYSIUM_TG_BOT_TOKEN") or os.environ.get("DLMM_TG_BOT_TOKEN")
    chat = os.environ.get("ELYSIUM_TG_CHAT_ID") or os.environ.get("DLMM_TG_CHAT_ID")
    if token and chat:
        try:
            body = urllib.parse.urlencode({"chat_id": chat, "text": text[:4000], "disable_web_page_preview": "true"}).encode()
            chain.urlopen(f"https://api.telegram.org/bot{token}/sendMessage", timeout=10, data=body).read()
        except Exception as exc:
            print(f"  (telegram failed: {exc})", file=sys.stderr)


def make_index(cfg: dict):
    return activity.Index(DATA, backfill_hours=float(cfg["scan"]["backfillHours"]), poll_sec=float(cfg["scan"]["pollSec"]))


# ------------------------------------------------------------- json files ----
def _jload(name: str, default):
    try:
        return json.loads((DATA / name).read_text())
    except (OSError, ValueError):
        return default


def _jsave(name: str, obj) -> None:
    DATA.mkdir(exist_ok=True)
    (DATA / name).write_text(json.dumps(obj, indent=1))


def watchlist() -> list[dict]:
    return _jload("watchlist.json", [])


def watch_set(pool: str, symbol: str, on: bool) -> list[dict]:
    cur = [w for w in watchlist() if w.get("pool") != pool]
    if on:
        cur.append({"pool": pool, "symbol": symbol, "addedAt": time.time()})
    _jsave("watchlist.json", cur)
    with _lock:
        _cache.pop("pools", None)
    return cur


# ------------------------------------------------------------------ pools ----
_build = threading.Lock()


def pool_rows(force: bool = False) -> dict:
    with _lock:
        hit = _cache.get("pools")
        if hit and not force and time.time() - hit["t"] < POOL_TTL:
            return hit["data"]
    with _build:                     # one build at a time; whoever waited gets the fresh one
        with _lock:
            hit = _cache.get("pools")
            if hit and time.time() - hit["t"] < 3:
                return hit["data"]
        data = STATE["book"].rows(watch=[w["pool"] for w in watchlist()])
        with _lock:
            _cache["pools"] = {"t": time.time(), "data": data}
    _ping_notify(data)
    return data


_ping_sent: dict = {}
_blast_at = {"t": 0.0}


def _fmt_usd(v) -> str:
    if v is None:
        return "?"
    return f"${v / 1e6:.2f}M" if v >= 1e6 else f"${v / 1e3:.1f}k" if v >= 1e3 else f"${v:.0f}"


def blast_text(data: dict) -> str | None:
    """DLMM-style top-N card: one block per PING pool, best first."""
    rows = {r["pool"]: r for r in data["rows"]}
    ping = [rows[x["pool"]] for x in data["ping"].get("rows") or [] if x["pool"] in rows]
    if not ping:
        return None
    out = [f"📡 ELYSIUM TOP {len(ping)} POOLS · {datetime.now():%H:%M}", f"filter: {data['ping'].get('filter', '')}", ""]
    for n, r in enumerate(ping, 1):
        c1 = (r.get("chg") or {}).get("1h")
        vm = r.get("volMcap24h")
        out += [f"{n}. {r['symbol']}/{r['quoteSymbol']} {r.get('dex') or ''} · fee {r['lpFeePct']}% · {r['verdict']['level']}",
                f"   🧹 {r.get('feePace24h') or 0:.1f}%/hari · 💰 fee 1j {_fmt_usd(r['fees'].get('1h'))} · 📊 TVL {_fmt_usd(r['tvlUsd'])}",
                f"   📌 mcap {_fmt_usd(r['mcapUsd'])} · 🥩 vol/mcap {vm if vm is not None else '?'}x · ⏳ 1j {f'{c1:+.1f}' if c1 is not None else '?'}% · ⏰ {r['ageHours'] or 0:.0f}j",
                f"   https://dexscreener.com/elysium/{r['pool']}"]
    return "\n".join(out)


def _ping_notify(data: dict) -> None:
    """Telegram (if set). ping.mode new: once per pool per 6 hours when it newly enters PING.
    blast: the whole top N every ping.blastEveryMin minutes (DLMM's card)."""
    p = CFG.get("ping") or {}
    if p.get("mode") == "blast":
        if time.time() - _blast_at["t"] >= float(p.get("blastEveryMin") or 30) * 60:
            txt = blast_text(data)
            if txt:
                _blast_at["t"] = time.time()
                notify(txt)
        return
    rows = {r["pool"]: r for r in data["rows"]}
    for p in data["ping"].get("new") or []:
        if time.time() - _ping_sent.get(p, 0) < 6 * 3600 or p not in rows:
            continue
        _ping_sent[p] = time.time()
        r = rows[p]
        notify(f"📡 PING baru: {r['symbol']}/{r['quoteSymbol']} fee {r['lpFeePct']}% · TVL ${r['tvlUsd'] or 0:,.0f} · "
               f"fee 1 jam ${r['fees'].get('1h') or 0:,.0f} ({(r['feePctDay'].get('1h') or 0):.1f}%/hari)\n"
               f"https://dexscreener.com/elysium/{p}")


# -------------------------------------------------------------- portfolio ----
_pf_build = threading.Lock()


def portfolio_of(wallet: str, force: bool = False) -> dict:
    key = ("pf", wallet.lower())
    with _lock:
        hit = _cache.get(key)
        if hit and not force and time.time() - hit["t"] < PF_TTL:
            return hit["data"]
    with _pf_build:                  # two tabs (or a tab and the auto loop) share one chain read
        with _lock:
            hit = _cache.get(key)
            if hit and time.time() - hit["t"] < 3:
                return hit["data"]
        cfg = CFG
        pf = portfolio.portfolio(wallet, cfg, DATA, STATE["book"])
        with _lock:
            _cache[key] = {"t": time.time(), "data": pf}
    _seen_tokens([r["token"] for r in pf["rows"]], [r["pool"] for r in pf["rows"]])
    return pf


def _pf_view(pf: dict) -> dict:
    """The portfolio plus the auto rules, which change without a chain read."""
    store = _auto_store()
    tw = node.trade_wallet() if node.key_configured() else {}
    if tw.get("ok") and tw.get("address", "").lower() == pf.get("wallet") and not pf.get("partial"):
        store.adopt_legacy(pf["rows"], time.time())
    left = [v for v in leftovers().values() if v.get("status") not in ("done", "gone") or time.time() - (v.get("checkedAt") or v.get("at") or 0) < 6 * 3600]
    return {**pf, "auto": store.view(), "autoCheckSec": _auto_check_sec(), "practice": practice_mode(), "leftovers": left,
            "tpChoices": list(TP_CHOICES)}


def _drop_pf_cache() -> None:
    with _lock:
        for k in [k for k in _cache if isinstance(k, tuple)]:
            _cache.pop(k, None)


def _seen_tokens(tokens: list[str], pool_ids: list[str]) -> None:
    """Remember every token a position held (and its pool), so Cleanup can find leftovers later."""
    d = _jload("tokens_seen.json", {})
    n = len(d)
    for t, p in zip(tokens, pool_ids):
        d.setdefault(t, p)
    if len(d) != n:
        _jsave("tokens_seen.json", d)


# ------------------------------------------------------------------ depth ----
DEPTH_TTL = 20
_spacing_v3: dict[str, int] = {}


def depth_of(wallet: str, gid: str) -> dict:
    """Liquidity depth of the pool around one position, plus that position's share of it."""
    row = next((r for r in portfolio_of(wallet)["rows"] if r["id"] == gid), None)
    if row is None:
        raise ValueError("posisi tidak ketemu (refresh portfolio)")
    pool, lo, hi = row["pool"], row["tickLower"], row["tickUpper"]
    if hi - lo > portfolio.LADDER_MAX_TICKS:
        raise ValueError("range posisi ini terlalu lebar buat digambar (full range)")
    key = ("depth", pool, lo, hi)
    with _lock:
        hit = _cache.get(key)
    if hit and time.time() - hit["t"] < DEPTH_TTL:
        d = hit["data"]
    else:
        if row["dex"] == "v4":
            spacing = int(row["key"].get("tickSpacing") or 0)
            tick = (chain.slot0s_v4([pool]).get(pool) or {}).get("tick")
        else:
            if pool not in _spacing_v3:
                _spacing_v3[pool] = chain.to_int(chain.words(chain.eth_call(pool, "0x" + chain.SEL["tickSpacing"]))[0], 24, True)
            spacing = _spacing_v3[pool]
            tick = (chain.slot0s_v3([pool]).get(pool) or {}).get("tick")
        if tick is None:
            raise chain.RpcError("harga pool gagal dibaca")
        d = depth.read(pool, row["dex"], spacing, tick, lo, hi)
        d["t"] = time.time()
        with _lock:
            _cache[key] = {"t": d["t"], "data": d}
    mine = sum(int(p["liquidity"]) for p in row["positions"] if p["tickLower"] <= d["tick"] < p["tickUpper"])
    return {**d, "id": gid, "mine": mine, "sharePct": mine / d["active"] * 100 if d["active"] else None,
            "ranges": [[p["tickLower"], p["tickUpper"]] for p in row["positions"]]}


# ------------------------------------------------------------- executor ----
# One wallet, one nonce sequence: a manual click and the auto loop never sign at the same time.
_trade_lock = threading.Lock()


def _key_args(pool: str) -> list[str]:
    """Hand the executor a v4 pool key we already have, so it does not look it up again."""
    pid = str(pool or "").lower()
    if len(pid) != 66:
        return []
    book, ix = STATE.get("book"), STATE.get("ix")
    key = (ix.keys.get(pid) if ix is not None else None) or (book.extra.get(pid) if book is not None else None)
    if not key or key.get("dex") == "v3":
        return []
    try:
        return ["--key", json.dumps({k: key[k] for k in ("currency0", "currency1", "fee", "tickSpacing", "hooks")})]
    except KeyError:
        return []


def sell_routes(pool: str | None, limit: int = 8) -> list[str]:
    """Other v4 pools of the same token with a USDC / HYPE / WHYPE side, busiest first, for the sale after a
    close: the position's own pool is often thin right after its liquidity left (see executor/swap.mjs)."""
    ix = STATE.get("ix")
    if not ix or not pool:
        return []
    pool = pool.lower()
    key = ix.keys.get(pool)
    q = chain.quote_side(key) if key else None
    if q is None:
        return []
    token = key["currency1" if q == 0 else "currency0"].lower()
    out = []
    for r in ix.rows():
        k = r.get("key") or {}
        pid = r["pool"].lower()
        if pid == pool or len(pid) != 66 or token not in (str(k.get("currency0", "")).lower(), str(k.get("currency1", "")).lower()):
            continue
        out.append(((r["win"]["24h"]["volQuote"] or 0) * (r.get("quoteUsd") or 0), pid))
    return [pid for _, pid in sorted(out, reverse=True)[:limit]]


def run_trade(script: str, args: list[str], wallet: str, timeout: int = 600, pool: str | None = None,
              title: str | None = None, symbol: str | None = None, auto_: bool = False, kind: str | None = None) -> dict:
    """Run an executor script for this wallet. Each run is one 📡 activity; its steps stream in as they happen."""
    args = list(args) + (_key_args(pool) if pool else [])
    if script in ("swap.mjs", "reenter.mjs", "cleanup.mjs"):
        tr = CFG.get("trade") or {}
        for flag, key, dflt in (("--slippage", "slippagePct", 1), ("--via", "swapVia", "auto"), ("--maxbelow", "maxBelowMarketPct", 15)):
            if flag not in args:
                args += [flag, str(tr.get(key, dflt))]
    if script in ("swap.mjs", "reenter.mjs") and pool and "--routes" not in args:
        routes = sell_routes(pool)
        if routes:
            args += ["--routes", ",".join(routes)]
    if practice_mode():
        args += ["--dry-run", "--owner", wallet]
    act = feed.start(kind or script.replace(".mjs", ""), title or script, symbol, auto_, practice_mode())
    if _trade_lock.locked():
        feed.step(act, "nunggu transaksi lain selesai (satu wallet, satu antrean)")
    with _trade_lock:
        res = node.run(script, args, timeout=timeout, on_progress=lambda p: feed.step(act, p.get("msg"), hash=p.get("hash"), ok=p.get("ok")))
    res["practice"] = practice_mode()
    res["activity"] = act["id"]
    feed.finish(act, res)
    _drop_pf_cache()
    return res


def _entry_snapshot(pool: str) -> dict | None:
    """The pool's entry check at the moment a position is opened, kept with it for 📊 Review."""
    r = _snapshot_row(str(pool or "").lower())
    if not r:
        return None
    v = r.get("verdict") or {}
    return {"level": v.get("level"), "gatesFailed": v.get("gatesFailed") or [], "flags": v.get("flags") or [],
            "feePace24h": r.get("feePace24h"), "chg1h": (r.get("chg") or {}).get("1h"), "ageHours": r.get("ageHours"),
            "volMcap24h": r.get("volMcap24h"), "tvlUsd": r.get("tvlUsd"), "mcapUsd": r.get("mcapUsd"),
            "clone": bool(r.get("clone")), "at": time.time()}


def _register(res: dict, kind: str, ids=None, **meta) -> str | None:
    """Remember what a successful, real open minted, so it shows as its own row."""
    ids = ids if ids is not None else res.get("positions")
    if not res.get("ok") or res.get("dryRun") or not ids:
        return None
    venue = res.get("venue")
    manager = res.get("manager")
    if not venue or not manager:
        return None
    try:
        return groups.register(DATA, venue, manager, ids, kind, **meta)
    except (OSError, ValueError) as exc:
        print(f"[groups] {exc}", file=sys.stderr, flush=True)
        return None


# ------------------------------------------------------------------ auto ----
# data/auto.json: one rule per position (see auto.py). While this process runs, a thread
# reads the portfolio every web.autoExitCheckMin minutes (default 1) and acts on armed rules. Nothing runs in the browser.
AUTO_CHECK_SEC = 60
TP_CHOICES = (3, 5, 10, 20)


def _auto_check_sec() -> int:
    try:
        return int(max(1, min(60, float(CFG["web"].get("autoExitCheckMin", 1)))) * 60)
    except (KeyError, TypeError, ValueError):
        return AUTO_CHECK_SEC


def _auto_store() -> auto.Store:
    return auto.Store(DATA)


def _find_row(wallet: str, gid: str, force: bool = False) -> dict | None:
    pf = portfolio_of(wallet, force=force)
    return next((r for r in pf["rows"] if r["id"] == gid), None)


def _ids(row: dict) -> str:
    return ",".join(str(p["tokenId"]) for p in row["positions"])


# ------------------------------------------------------------- leftovers ----
# data/leftovers.json: {"<pool>|<token>": {"pool", "token", "symbol", "amount", "tries", "status", "msg", "at"}}
# A close went through but the token did not sell (pool too thin, price moved, node lagging):
# the server tries the sale again on every auto check, up to SELL_TRIES times, then leaves it
# for Cleanup. (RH Terminal / DLMM)
SELL_TRIES = 6
_left_lock = threading.Lock()


def leftovers() -> dict:
    return _jload("leftovers.json", {})


def queue_leftover(res: dict, row: dict) -> bool:
    if res.get("requiresAttention") and not res.get("retrySale"):    # the sale may still land: never a second one
        return False
    left = res.get("leftover")
    if res.get("dryRun") or not left or not left.get("amount") or int(left["amount"]) <= 0:
        return False
    k = f"{left['pool']}|{left['token']}"
    with _left_lock:
        d = leftovers()
        d[k] = {"pool": left["pool"], "token": left["token"], "symbol": row.get("symbol"), "amount": str(left["amount"]),
                "tries": 0, "status": "selling", "at": time.time(), "id": row.get("id"),
                "msg": f"closed, token belum kejual ({(res.get('saleError') or 'sebagian sisa')[:100]}): dicoba jual lagi tiap cek"}
        _jsave("leftovers.json", d)
    notify(f"⚠ {row.get('symbol')}: posisi ketutup tapi token belum kejual. Dicoba lagi tiap cek, maks {SELL_TRIES}x.")
    return True


def _say_queued(res: dict) -> None:
    """The result stays "needs a look" (the position is closed, the token is not sold) and says what happens next."""
    res.update(saleQueued=True, error=f"Posisi sudah ketutup, token belum kejual. Dijual ulang otomatis tiap cek, maks {SELL_TRIES}x.")


def retry_queued(sell, max_age: float = 86400) -> list[dict]:
    """Sell what a close left behind, through LP Terminal's own guarded trade. sell(entry) -> result. Returns what was sold.

    One sale per call, the one that waited longest: the auto rules must not wait for a row of them. Stops for good as soon as an outcome is not certain, so nothing is ever sold twice."""
    with _left_lock:
        d, now = leftovers(), time.time()
        old = [v for v in d.values() if v.get("status") == "selling" and now - float(v.get("at") or 0) >= max_age]
        for v in old:
            v.update(status="failed", checkedAt=now, msg="belum kejual dalam 24 jam, nggak dicoba lagi. Pakai Cleanup.")
        if old:
            _jsave("leftovers.json", d)
        todo = sorted(((k, v) for k, v in d.items() if v.get("status") == "selling"), key=lambda x: x[1].get("checkedAt") or x[1]["at"])[:1]
    sold = []
    for k, v in todo:
        res = sell(v)
        if res.get("dryRun") or res.get("sent") is False and (res.get("locked") or res.get("notReady")):
            continue                                     # busy wallet or a bad connection: not a try
        tries = int(v.get("tries") or 0) + 1
        left = res.get("left")
        rest = int(left) if left is not None and str(left).isdigit() else 0
        if res.get("ok") and not rest:
            new = {"status": "done", "msg": f"token dijual (percobaan {tries})"}
        elif rest and res.get("status") == "partial" and res.get("hash") and tries < SELL_TRIES:
            new = {"amount": str(rest), "msg": f"sebagian kejual, sisa dicoba lagi ({tries}/{SELL_TRIES})"}
        elif res.get("sent") is False and not res.get("requiresAttention") and tries < SELL_TRIES:
            new = {"msg": f"belum kejual (coba {tries}/{SELL_TRIES}): {(res.get('error') or '')[:100]}"}
        elif res.get("sent") is False and not res.get("requiresAttention") and "nggak ada saldo" in str(res.get("error")):
            new = {"status": "gone", "msg": "token sudah nggak ada di wallet"}
        elif res.get("sent") is False and not res.get("requiresAttention"):
            new = {"status": "failed", "msg": f"gagal dijual {tries}x: {(res.get('error') or '')[:120]}. Pakai Cleanup."}
        else:
            new = {"status": "failed", "msg": "hasil jual belum pasti. Cek wallet dulu, lalu pakai Cleanup kalau token masih ada."}
        with _left_lock:
            d = leftovers()
            if k not in d or d[k].get("at") != v.get("at"):
                continue
            d[k].update(new, tries=tries, checkedAt=time.time())
            _jsave("leftovers.json", d)
        if new.get("status") in ("done", "failed"):
            notify(f"{'✅' if new['status'] == 'done' else '❌'} {v.get('symbol')}: {new['msg']}")
        if new.get("status") == "done":
            sold.append(v)
    return sold


def retry_sells(cfg: dict, wallet: str) -> None:
    with _left_lock:
        todo = {k: v for k, v in leftovers().items() if v.get("status") == "selling"}
    for k, v in todo.items():
        args = ["--pool", v["pool"], "--token", v["token"], "--to", "usdc", "--amount", str(v["amount"]),
                "--cap-balance", "--maxloss", str(cfg["trade"]["maxLossPct"])]
        res = run_trade("swap.mjs", args, wallet, 300, pool=v["pool"], kind="sell", auto_=True, symbol=v.get("symbol"),
                        title=f"Jual sisa {v.get('symbol') or 'token'} → USDC (coba {int(v.get('tries') or 0) + 1}/{SELL_TRIES})")
        tries = int(v.get("tries") or 0) + 1
        ok = bool(res.get("ok"))
        with _left_lock:
            d = leftovers()
            if k not in d:
                continue
            e = d[k]
            if res.get("dryRun"):
                e.update(tries=tries, msg=f"practice: jual {tries}x disimulasikan, tidak ada yang dikirim")
                if tries >= SELL_TRIES:
                    e["status"] = "done"
            elif ok and res.get("left") and int(res["left"]) > 0 and tries < SELL_TRIES:
                e.update(amount=str(res["left"]), tries=tries, msg=f"sebagian kejual, sisa dicoba lagi ({tries}/{SELL_TRIES})")
            elif ok:
                e.update(status="done", tries=tries,
                         msg=f"{'token dijual' if res.get('hash') else 'token udah nggak ada di wallet'} (percobaan {tries})")
            elif tries >= SELL_TRIES:
                e.update(status="failed", tries=tries, msg=f"gagal dijual {tries}x: {(res.get('error') or '')[:120]}. Pakai Cleanup.")
            else:
                e.update(tries=tries, msg=f"belum kejual (coba {tries}/{SELL_TRIES}): {(res.get('error') or '')[:100]}")
            e["checkedAt"] = time.time()
            _jsave("leftovers.json", d)
            status, msg = e["status"], e["msg"]
        if status != "selling":
            append("closes.jsonl", {"ts": _now_iso(), "source": "leftover-sell", "pool": v["pool"], "symbol": v.get("symbol"),
                                    "tries": tries, **{x: res.get(x) for x in ("ok", "error", "hash", "practice")}})
            notify(f"{'✅' if status == 'done' else '❌'} {v.get('symbol')}: {msg}")


def _journal(row: dict, res: dict, how: str, auto_: bool) -> None:
    """A real close (not practice, not a no-op) goes into the journal for 📊 Review."""
    if not res.get("ok") or res.get("dryRun") or res.get("noop") or res.get("notReady"):
        return
    try:
        journal.record(DATA, row, how, auto_, res.get("newId"))
    except Exception as exc:
        print(f"[journal] {exc}", file=sys.stderr, flush=True)


def _carry(row: dict) -> dict:
    """What a re-entry or a flip hands to the next position: the deposit basis, the chain and its entry check."""
    basis = row["depositUsd"] / row["quoteUsd"] if row.get("depositUsd") and row.get("quoteUsd") else None
    return {"depositQuote": basis, "rebalances": int(row.get("rebalances") or 0) + 1, "originAt": row.get("openedAt"),
            "origin": row.get("origin") or row.get("id"), "entry": row.get("entry")}


def do_flip(row: dict, wallet: str, to: str, auto_: bool = False) -> dict:
    """Bid-ask flip: close and re-open on the other side of the price without selling (see auto.py)."""
    args = ["--pool", row["pool"], "--ids", _ids(row), "--flip", to, "--same"]
    res = run_trade("reenter.mjs", args, wallet, 900, pool=row["pool"], kind="flip", auto_=auto_, symbol=row.get("symbol"),
                    title=f"Flip {row.get('symbol')} → {to}")
    if res.get("ok") and not res.get("dryRun"):
        kind = "ask" if to == "ask" else ("ladder" if row.get("posCount", 1) > 1 else "range")
        res["newId"] = _register(res, kind, **_carry(row))
    elif not res.get("ok") and not res.get("notReady"):
        res["sent"] = res.get("sent") or any(x.get("hash") for x in res.get("steps") or [])
    _journal(row, res, "flip", auto_)
    if res.get("ok") and not res.get("dryRun"):
        append("flips.jsonl", {"ts": _now_iso(), "id": row["id"], "pool": row["pool"], "symbol": row.get("symbol"), "to": to,
                               "auto": auto_, "newId": res.get("newId"), "pnlUsd": row.get("pnlUsd")})
    return res


def do_exit(row: dict, wallet: str, cfg: dict, auto_: bool = False) -> dict:
    """Close every NFT of the position and sell the token back to the quote.

    A close that went through with the token unsold counts as done for the position: the
    sale is queued and retried, so an auto rule does not stop on it.
    """
    args = ["--pool", row["pool"], "--ids", _ids(row), "--maxloss", str(cfg["trade"]["maxLossPct"])]
    res = run_trade("reenter.mjs", args, wallet, 900, pool=row["pool"], kind="closeswap", auto_=auto_,
                    symbol=row.get("symbol"), title=f"Close + swap {row.get('symbol')}")
    if not res.get("ok") and queue_leftover(res, row):
        if res.get("requiresAttention"):
            _say_queued(res)
        elif auto_:
            res.update(ok=True, note=f"closed; token belum kejual, dicoba lagi tiap cek (maks {SELL_TRIES}x)")
        else:
            res["note"] = f"closed; swap gagal ({res.get('saleError') or 'coba Swap manual'}) — masuk antrean auto-retry"
    _journal(row, res, "closeswap", auto_)
    return res


def do_reentry(row: dict, wallet: str, cfg: dict, auto_: bool = False) -> dict:
    """Close, sell the token, re-open the same shape (same widths, quote-only) at the current price.

    The deposit basis is carried to the new position, so its PnL spans every re-entry.
    """
    args = ["--pool", row["pool"], "--ids", _ids(row), "--maxloss", str(cfg["trade"]["maxLossPct"]), "--reopen", "--same"]
    res = run_trade("reenter.mjs", args, wallet, 900, pool=row["pool"], kind="reentry", auto_=auto_,
                    symbol=row.get("symbol"), title=f"Re-entry {row.get('symbol')}")
    if queue_leftover(res, row) and res.get("requiresAttention"):
        _say_queued(res)
    if res.get("ok") and not res.get("dryRun") and not res.get("noop"):
        carry = _carry(row)
        carry["depositQuote"] = carry["depositQuote"] or res.get("reopenedQuote")
        res["newId"] = _register(res, "ladder" if row.get("posCount", 1) > 1 else "range", **carry)
    elif not res.get("ok"):
        res["sent"] = res.get("sent") or any(x.get("hash") for x in res.get("steps") or [])
    _journal(row, res, "reentry", auto_)
    return res


def auto_once(cfg: dict, wallet: str) -> list[dict]:
    store = _auto_store()
    view = store.view()
    if view["global"]["paused"] or not any(r.get("status") == "armed" for r in view["rules"].values()):
        return []
    pf = portfolio_of(wallet, force=True)
    for r in pf["rows"]:                       # the pool's entry check now, for the re-entry gate
        snap = _snapshot_row(r["pool"])
        r["entryGates"] = ((snap or {}).get("verdict") or {}).get("gatesFailed") if snap else None

    def execute(action, rule, row, decision):
        if action == "exit":
            res = do_exit(row, wallet, cfg, auto_=True)
        elif action == "flip":
            res = do_flip(row, wallet, decision["to"], auto_=True)
        else:
            res = do_reentry(row, wallet, cfg, auto_=True)
        append("closes.jsonl", {"ts": _now_iso(), "source": "auto", "id": row["id"], "pool": row["pool"],
                                "symbol": row["symbol"], "ids": _ids(row), "rule": f"{action}: {decision['reason']}",
                                "pnlPct": row.get("pnlPct"), "ok": res.get("ok"), "error": res.get("error"),
                                "practice": res.get("practice"), "newId": res.get("newId")})
        return res

    return auto.run_once(store, pf["rows"], bool(pf.get("partial")), time.time(), execute, notify)


# ----------------------------------------------------------------- tight ----
def _tight_store() -> tight.Store:
    return tight.Store(DATA)


def _tight_view(width: str | None, target: str | None) -> dict:
    """Signals from the pool snapshot already in memory. Does not start a new chain poll."""
    store = _tight_store()
    cfg = store.config()
    screen = dict(cfg)
    if width not in (None, ""):
        screen["widthPct"] = tight.sanitize_config({"widthPct": width}, screen)["widthPct"]
    if target not in (None, ""):
        screen["targetPctPerHour"] = tight.sanitize_config({"targetPctPerHour": target}, screen)["targetPctPerHour"]
    with _lock:
        hit = _cache.get("pools")
    data = hit["data"] if hit else pool_rows(False)
    ix = STATE.get("ix")
    now = time.time()
    coverage = (data.get("index") or {}).get("coverageHours") or 0
    fee_source = "index" if coverage >= 1 else "perkiraan volume × fee, jendela index belum sejam"
    cards = []
    for r in data.get("rows") or []:
        if r.get("tick") is None:
            continue
        key = r.get("key") or {}
        points = ix.series(r["pool"]) if ix is not None else []
        cards.append(tight.screen_row({
            "pool": r["pool"], "symbol": r.get("symbol"), "quoteSymbol": r.get("quoteSymbol"),
            "dex": r.get("dex"), "tick": r.get("tick"), "tickSpacing": r.get("tickSpacing") or 0,
            "fees1h": (r.get("fees") or {}).get("1h"), "tvlUsd": r.get("tvlUsd"),
            "vol1h": (r.get("vol") or {}).get("1h"), "swaps1h": (r.get("swaps") or {}).get("1h"),
            "feePpm": r.get("lpFee"), "feeSource": fee_source, "feeWindowSec": 3600,
            "hooks": r.get("hooks"), "quoteIsToken0": key.get("currency0") == r.get("quote"),
            "notionalUsd": data.get("sizeUsd"), "dynamicFee": r.get("dynamicFee"),
        }, points, now, screen))
    prev = store.signals()
    nxt = {}
    for c in cards:
        st = tight.apply_hysteresis((prev.get(c["pool"]) if c.get("pool") else None),
                                    bool(c["verdict"]["rawAbove"] and c["supported"]),
                                    now, int(screen["enterPolls"]), int(screen["exitPolls"]))
        if c.get("pool"):
            nxt[c["pool"]] = st
        c["listed"] = bool(st.get("on"))
        c["passes"] = int(st.get("above") or 0)
    store.save_signals(nxt)
    rank = {"lolos filter": 0, "di bawah target": 1}
    tvl = {r["pool"]: r.get("tvlUsd") or 0 for r in data.get("rows") or []}
    for c in cards:
        c["tvlUsd"] = tvl.get(c["pool"])
    keep = [c for c in cards if c["supported"] and c["verdict"]["grossPctPerHour"] is not None
            and (c["listed"] or (c["tvlUsd"] or 0) >= 1000)]
    keep.sort(key=lambda c: (not c["listed"], rank.get(c["verdict"]["status"], 2), -(c["verdict"]["grossPctPerHour"] or -1)))
    age = None if not hit else max(0, now - hit["t"])
    astore = _auto_store()
    return {
        "t": now, "screen": {"widthPct": screen["widthPct"], "targetPctPerHour": screen["targetPctPerHour"]},
        "rows": keep[:40], "scanned": len(cards), "listed": sum(1 for c in cards if c["listed"]),
        "rejected": sum(1 for c in cards if c["verdict"]["status"] == "tidak cocok"),
        "feeSource": fee_source, "snapshotAgeSec": age, "auto": astore.view(), "log": astore.log_tail(12),
        "autoCheckSec": _auto_check_sec(), "practice": practice_mode(),
        "note": "Daftar ini tidak membuka posisi sendiri. %/jam adalah fee seluruh pool dibagi TVL, bukan fee posisi lo.",
    }


# ------------------------------------------------------------- auto view ----
def _auto_view() -> dict:
    """Limits, armed rules and the last decisions, for the ⚙ Auto window in Portfolio."""
    store = _auto_store()
    return {**store.view(), "log": store.log_tail(20), "autoCheckSec": _auto_check_sec(), "practice": practice_mode(),
            "tpChoices": list(TP_CHOICES)}


def _snapshot_row(pool: str) -> dict | None:
    with _lock:
        hit = _cache.get("pools")
    rows = (hit["data"].get("rows") if hit else None) or []
    return next((r for r in rows if r["pool"] == pool), None)


# ---------------------------------------------------------------- cleanup ----
def cleanup_list(wallet: str) -> list[dict]:
    """Tokens this wallet's ladders have held, with a balance now, each with its deepest USDC/HYPE pool."""
    seen = _jload("tokens_seen.json", {})
    toks = [t for t in seen if t not in (chain.USDC, chain.WHYPE, chain.ZERO)]
    if not toks:
        return []
    bals = chain.multicall([(t, chain.SEL["balanceOf"] + chain.addr_word(wallet)) for t in toks])
    book = STATE["book"]
    meta = book.tokens(toks)
    rows = (pool_rows().get("rows") or [])
    out = []
    for t, b in zip(toks, bals):
        raw = chain.to_int(chain.words(b)[0]) if b else 0
        if not raw:
            continue
        cands = [r for r in rows if r["token"] == t and r["tvlUsd"]]
        best = max(cands, key=lambda r: r["tvlUsd"]) if cands else None
        pool = best["pool"] if best else seen[t]
        px = best["priceUsd"] if best else None
        dec = (meta.get(t) or {}).get("decimals", 18)
        out.append({"token": t, "symbol": (meta.get(t) or {}).get("symbol"), "pool": pool, "raw": str(raw), "decimals": dec,
                    "balance": raw / 10 ** dec, "priceUsd": px, "valueUsd": raw / 10 ** dec * px if px else 0})
    return out


def _resolve_swap_token(wallet: str, tokens: list[dict], token: str) -> dict | None:
    """Find a token in cleanup_list, or read balance + metadata on-chain for any ERC-20 address."""
    addr = str(token or "").strip().lower()
    t = next((x for x in tokens if x["token"] == addr), None)
    if t or not (addr.startswith("0x") and len(addr) == 42) or addr == chain.USDC:
        return t
    bals = chain.multicall([(addr, chain.SEL["balanceOf"] + chain.addr_word(wallet))])
    raw = chain.to_int(chain.words(bals[0])[0]) if bals and bals[0] else 0
    if not raw:
        return None
    meta = STATE["book"].tokens([addr]).get(addr) or {}
    rows = (pool_rows().get("rows") or [])
    cands = [r for r in rows if r["token"] == addr and r["tvlUsd"]]
    best = max(cands, key=lambda r: r["tvlUsd"]) if cands else None
    dec = meta.get("decimals", 18)
    px = best["priceUsd"] if best else None
    return {"token": addr, "symbol": meta.get("symbol") or addr[:8], "pool": best["pool"] if best else None,
            "raw": str(raw), "decimals": dec, "balance": raw / 10 ** dec, "priceUsd": px,
            "valueUsd": raw / 10 ** dec * px if px else 0}


def _pool_quote(pool: str) -> str:
    ix = STATE.get("ix")
    key = (ix.keys.get(pool.lower()) if ix else None) or {}
    q = chain.quote_side(key) if key else None
    return key["currency0" if q == 0 else "currency1"].lower() if q is not None else chain.USDC


def swap_quote(tokens: list[dict], token: str, pct: float, slippage: float, to_usdc: bool = True) -> dict:
    """KyberSwap's quote for selling pct% of a wallet token directly into USDC (or pool quote)."""
    t = next((x for x in tokens if x["token"] == token.lower()), None)
    if not t:
        return {"ok": False, "error": "token nggak ada di wallet"}
    raw = int(int(t["raw"]) * max(1.0, min(100.0, pct)) / 100)
    qt = chain.USDC if to_usdc or not t.get("pool") else _pool_quote(t["pool"])
    qdec = chain.DECIMALS.get(qt, 18)
    qusd = 1.0 if qt == chain.USDC else (STATE["ix"].hype_usd() if STATE.get("ix") else None)
    in_usd = raw / 10 ** t["decimals"] * t["priceUsd"] if t.get("priceUsd") else None
    out = {"ok": True, "token": t["token"], "symbol": t.get("symbol"), "amount": raw / 10 ** t["decimals"], "inUsd": in_usd,
           "quote": chain.QUOTE_SYMBOL.get(qt, "USDC"), "slippagePct": slippage}
    try:
        k = kyber.quote(t["token"], qt, raw)
    except Exception as e:
        return {**out, "kyber": None, "error": str(e)[:160]}
    got = k["amountOut"] / 10 ** qdec
    worst = got * (1 - slippage / 100)
    out.update(kyber={"out": got, "min": worst, "dexes": k["dexes"], "gasUsd": k["gasUsd"]},
               outUsd=got * qusd if qusd else None, minUsd=worst * qusd if qusd else None)
    if in_usd and qusd:
        out["belowPct"] = (1 - worst * qusd / in_usd) * 100
    return out

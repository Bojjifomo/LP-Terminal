"""Wallets seen on DLMM Pro: who they are, what they hold now, how they play, and what tends to work.

Read-only, public addresses only. Three sources:
  - a public directory of wallets seen on the program (refreshed about every two hours by its owner);
  - positions opened since then, read from the chain, so new wallets show up without the directory;
  - Meteora's API for every number shown.

Kept in data/dlmm_pro/wallets.db. Nothing runs until the tab is opened for the first time. After
that, history is refreshed in the background; open positions are only read while someone is looking.
"""
from __future__ import annotations

import base64
import json
import sqlite3
import statistics
import sys
import threading
import time
from collections import defaultdict
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from pathlib import Path

from lp_terminal.adapters.base import http_json
from lp_terminal.core import backlog, ta_range
from lp_terminal.core.paper_arena import num

from . import engine

DIRECTORY = "https://raw.githubusercontent.com/damir1233212/dlmm-pro-wallets/main/data/wallets.json"
PROGRAM = "dPro1D5wiqnGMH8vMDG23jh35btTHoWdyqXjqkqxe8n"
WORKERS, CAP = 10, 500
DIR_EVERY, HIST_EVERY, FAV_LIVE, LIVE_EVERY = 3600, 6 * 3600, 60, 300
CHAIN_EVERY, CHAIN_IDLE, WATCH_FOR = 300, 1800, 300
POOL_SAMPLE, POOL_PAGES, MIN_POSITIONS = 8, 6, 10
_ALPHABET = "123456789ABCDEFGHJKLMNPQRSTUVWXYZabcdefghijkmnopqrstuvwxyz"

SCHEMA = """
CREATE TABLE IF NOT EXISTS wallets(w TEXT PRIMARY KEY, wl INT, kind TEXT, src TEXT, closed INT DEFAULT 0, dep REAL DEFAULT 0,
  last REAL DEFAULT 0, fav INT DEFAULT 0, hist_at REAL DEFAULT 0, profile TEXT);
CREATE TABLE IF NOT EXISTS results(w TEXT, pool TEXT, closed INT, pnl REAL, dep REAL, fees REAL, last REAL, PRIMARY KEY(w, pool));
CREATE TABLE IF NOT EXISTS pos(id TEXT PRIMARY KEY, w TEXT, pool TEXT, opened REAL, closed REAL, dep REAL, pnl REAL, fee REAL,
  depth REAL, n INT, quote REAL);
CREATE INDEX IF NOT EXISTS pos_w ON pos(w, closed);
CREATE TABLE IF NOT EXISTS pools(pool TEXT PRIMARY KEY, name TEXT, created REAL, fee REAL, major INT);
CREATE TABLE IF NOT EXISTS kv(k TEXT PRIMARY KEY, v TEXT);
"""


def b58(raw: bytes) -> str:
    n, out = int.from_bytes(raw, "big"), ""
    while n:
        n, r = divmod(n, 58)
        out = _ALPHABET[r] + out
    return "1" * (len(raw) - len(raw.lstrip(b"\0"))) + out


POSITION_DISC = b58(bytes([191, 127, 182, 83, 240, 21, 253, 160]))          # Anchor discriminator of PositionArray


def median(values):
    values = [v for v in values if v is not None]
    return statistics.median(values) if values else None


# ---------------------------------------------------------------- one position ----
def shape(p: dict) -> dict | None:
    """How a position was set up. Depth is the whole span, top edge to bottom edge, in percent.
    `quote` is the share of the deposit that was SOL / USDC / USDT."""
    x, y = p.get("token_x"), p.get("token_y")
    inverted = y not in engine.QUOTES and x in engine.QUOTES
    if y not in engine.QUOTES and not inverted:
        return None
    ranges = p.get("opening_ranges") or []
    lows, highs = [num(r.get("min_price")) for r in ranges], [num(r.get("max_price")) for r in ranges]
    if not ranges or not all(lows) or not all(highs):
        return None
    put = p.get("all_time_deposits") or {}
    dep = engine._usd(put)
    side = num((put.get("token_x" if inverted else "token_y") or {}).get("usd"), 0.0)
    return {"depth": round((1 - min(lows) / max(highs)) * 100, 3), "n": len(ranges), "quote": round(side / dep, 4) if dep > 0 else None, "dep": dep}


def sane(pnl, dep) -> bool:
    """A result above the deposit, or above $5k, is a mispriced coin in the API and not a trade result. Left out on both sides."""
    return pnl is not None and dep is not None and dep > 0 and abs(pnl) <= min(5000.0, dep)


def profile(results: list, positions: list) -> dict:
    """results: (pnl, dep, fees, closed) per pool. positions: the sampled closed ones."""
    good = [r for r in results if sane(r[0], r[1])]
    out = {"pools": len(good), "skipped": len(results) - len(good), "positions": sum(r[3] or 0 for r in good), "sample": len(positions)}
    if good:
        pnl, dep = sum(r[0] for r in good), sum(r[1] for r in good)
        out.update(pnl=pnl, dep=dep, fees=sum(r[2] or 0 for r in good), roi=pnl / dep * 100, win=sum(r[0] > 0 for r in good) / len(good) * 100,
                   exBest=pnl - max(r[0] for r in good))
    label = "few"
    if len(good) >= 5:
        label = "good" if len(good) >= 10 and out["pnl"] > 50 and out["exBest"] > 0 and out["roi"] >= 0.2 else "bad" if out["pnl"] < -20 else "mixed"
    out["label"] = label
    if positions:
        pcts = [p["pnl"] / p["dep"] * 100 for p in positions]
        out.update(size=median(p["dep"] for p in positions), hold=median(p["hold"] for p in positions), depth=median(p["depth"] for p in positions),
                   slices=median(p["n"] for p in positions), poolAge=median(p["age"] for p in positions), poolFee=median(p["poolFee"] for p in positions),
                   quoteOnly=sum((p["quote"] or 0) > 0.98 for p in positions) / len(positions) * 100, worstPct=min(pcts), worstUsd=min(p["pnl"] for p in positions),
                   posWin=sum(p["pnl"] > 0 for p in positions) / len(positions) * 100)
    return out


# ---------------------------------------------------------------- analytics ----
CUTS = (("hold", "Lama tahan", lambda p: p["hold"], (0, 2, 10, 30, 60, 180, 720, 1e12), "min"),
        ("depth", "Dalamnya range", lambda p: p["depth"], (0, 10, 20, 35, 50, 70, 85, 100.1), "%"),
        ("age", "Umur pool waktu masuk", lambda p: p["age"], (0, 0.25, 1, 4, 24, 72, 1e12), "h"),
        ("side", "Modal yang dimasukin", lambda p: p["quote"], (0, 0.02, 0.98, 1.01), "side"),
        ("fee", "Fee pool", lambda p: p["poolFee"], (0, 0.9, 1.5, 2.5, 5, 101), "fee"))


def _span(a, b, unit) -> str:
    n = lambda v: f"{v:g}".replace(".", ",")  # noqa: E731
    if unit == "side":
        return {0: "Token doang", 0.02: "Dua sisi", 0.98: "SOL/USDC doang"}[a]
    if unit == "fee":
        return f"Di bawah {n(b)}%" if a == 0 else f"{n(a)}% ke atas" if b > 100 else f"{n(a)}–{n(b)}%"
    if unit == "%":
        return f"{n(a)}–{n(min(b, 100))}%"
    say = (lambda v: f"{n(v)} mnt" if v < 60 else f"{n(v / 60)} jam") if unit == "min" else (lambda v: f"{n(v * 60)} mnt" if v < 1 else f"{n(v)} jam" if v < 48 else f"{n(v / 24)} hari")
    return f"Di bawah {say(b)}" if a == 0 else f"{say(a)} ke atas" if b > 1e9 else f"{say(a)} – {say(b)}"


def cuts(positions: list[dict]) -> list[dict]:
    """Results per bucket. The middle wallet counts, so one very active wallet can't decide a bucket."""
    out = []
    for key, name, value, edges, unit in CUTS:
        rows = []
        for a, b in zip(edges, edges[1:]):
            here = [p for p in positions if value(p) is not None and a <= value(p) < b]
            by = defaultdict(lambda: [0, 0.0, 0.0])
            for p in here:
                w = by[p["w"]]
                w[0] += 1
                w[1] += p["pnl"]
                w[2] += p["dep"]
            each = [pnl / dep * 100 for n, pnl, dep in by.values() if n >= 3]
            pcts = sorted(p["pnl"] / p["dep"] * 100 for p in here)
            rows.append({"label": _span(a, b, unit), "n": len(here), "wallets": len(each), "enough": len(each) >= 20,
                         "win": sum(x > 0 for x in pcts) / len(pcts) * 100 if pcts else None, "roi": median(each), "bad10": pcts[len(pcts) // 10] if pcts else None})
        ranked = sorted((r for r in rows if r["enough"]), key=lambda r: -r["roi"])
        best = ranked[0]["label"] if len(ranked) > 1 and ranked[0]["roi"] > 0 else None
        out.append({"key": key, "name": name, "rows": [{**r, "best": r["label"] == best} for r in rows], "best": best})
    return out


# ---------------------------------------------------------------- store ----
class Store:
    def __init__(self, folder: Path, clock=time.time):
        self.path, self.clock, self.lock = Path(folder) / "wallets.db", clock, threading.Lock()
        self.live: dict[str, dict] = {}                                    # open positions are only worth keeping in memory
        self.watched, self.blocked, self.problem = 0.0, 0.0, None
        self.wake, self.cache = threading.Event(), {}

    @property
    def started(self) -> bool:
        return self.path.exists()

    @contextmanager
    def db(self, write: bool = False):
        self.path.parent.mkdir(parents=True, exist_ok=True)
        con = sqlite3.connect(self.path, timeout=15)
        con.row_factory = sqlite3.Row
        try:
            if write:
                with self.lock, con:
                    con.executescript(SCHEMA)
                    yield con
            else:
                yield con
        finally:
            con.close()

    def look(self) -> None:
        """Someone is looking at the tab. The first look creates the database, which is what starts the work."""
        if not self.started:
            with self.db(True):
                pass
        idle = self.clock() - self.watched > LIVE_EVERY
        self.watched = self.clock()
        if idle:
            self.wake.set()

    def kv(self, key: str, default=None):
        with self.db() as c:
            row = c.execute("SELECT v FROM kv WHERE k=?", (key,)).fetchone()
        return json.loads(row["v"]) if row else default

    def put(self, **values) -> None:
        with self.db(True) as c:
            c.executemany("REPLACE INTO kv VALUES(?,?)", [(k, json.dumps(v)) for k, v in values.items()])

    # ------------------------------------------------------------ who
    def refresh_directory(self) -> None:
        got, rows = read_directory(), []
        for r in got["wallets"]:
            try:
                rows.append((engine.address(r["wallet"]), int(r["whitelisted"]) if isinstance(r.get("whitelisted"), bool) else None, "wallet" if r.get("account_type") == "EOA" else "program",
                             int(num(r.get("closed_positions"), 0)), num(r.get("all_time_deposits_usd"), 0.0), num(r.get("last_activity_at"), 0.0)))
            except (engine.ProError, KeyError, TypeError, ValueError):
                continue
        if not rows:
            raise engine.ProError("Daftar wallet publik kosong atau formatnya berubah.")
        with self.db(True) as c:
            c.executemany("INSERT INTO wallets(w,wl,kind,src,closed,dep,last) VALUES(?,?,?,'dir',?,?,?) ON CONFLICT(w) DO UPDATE SET wl=excluded.wl, kind=excluded.kind, "
                          "src='dir', closed=max(closed,excluded.closed), dep=max(dep,excluded.dep), last=max(last,excluded.last)", rows)
        self.put(dirMade=str(got.get("generated_at_utc") or "")[:25])

    def refresh_pools(self) -> None:
        """Names, creation times and fees. Newest first, so later runs stop at the first page without news."""
        page = 1
        while True:
            got = engine.fetch("pro", "pools", page_size=1000, page=page, sort_by="pool_created_at:desc")
            rows = []
            for p in got["data"]:
                try:
                    x, y = p["token_x"], p["token_y"]
                    coin, quote = (y, x) if y["address"] not in engine.QUOTES and x["address"] in engine.QUOTES else (x, y)
                    rows.append((p["address"], f"{str(coin.get('symbol') or '?')[:24]}/{str(quote.get('symbol') or '?')[:12]}", num(p.get("created_at"), 0.0) / 1000,
                                 num((p.get("pool_config") or {}).get("base_fee_pct")), int({x["address"], y["address"]} <= set(engine.QUOTES))))
                except (KeyError, TypeError):
                    continue
            with self.db(True) as c:
                before = c.execute("SELECT count(*) FROM pools").fetchone()[0]
                c.executemany("REPLACE INTO pools VALUES(?,?,?,?,?)", rows)
                new = c.execute("SELECT count(*) FROM pools").fetchone()[0] - before
            if page >= num(got.get("pages"), 1) or (new < len(rows) and self.kv("poolsFull")):
                break
            page += 1
        self.put(poolsFull=True)

    def discover(self, call, pause=time.sleep, most: int = 10, budget: float = 15.0) -> int:
        """Wallets that opened a position since the last look. `call(method, params)` is a Solana RPC call.
        The first run only remembers what is already there: the directory covers those.
        A slow or full RPC ends the run early: the rest of the tab must not wait for it."""
        start = time.monotonic()
        got = call("getProgramAccounts", [PROGRAM, {"encoding": "base64", "dataSlice": {"offset": 40, "length": 32}, "filters": [{"memcmp": {"offset": 0, "bytes": POSITION_DISC}}]}])
        now = {b58(base64.b64decode(a["account"]["data"][0])) for a in got}
        seen = self.kv("mints")
        if seen is None:
            self.put(mints=sorted(now))
            return 0
        seen, found = set(seen) & now, 0
        for mint in sorted(now - seen)[:most]:
            if time.monotonic() - start > budget:
                break
            try:
                pause(0.7)
                sigs = call("getSignaturesForAddress", [mint, {"limit": 1000}])
                pause(0.7)
                tx = call("getTransaction", [sigs[-1]["signature"], {"encoding": "json", "maxSupportedTransactionVersion": 1}])
                owner = engine.address(next(b["owner"] for b in tx["meta"]["postTokenBalances"] if b["mint"] == mint))
            except (ta_range.RateLimited, OSError):
                break
            except Exception:
                continue                                                   # still unseen, so the next run tries again
            seen.add(mint)
            with self.db(True) as c:
                found += c.execute("INSERT OR IGNORE INTO wallets(w,src,last) VALUES(?,'chain',?)", (owner, self.clock())).rowcount
        self.put(mints=sorted(seen))
        return found

    def tracked(self) -> list[sqlite3.Row]:
        with self.db() as c:
            return c.execute("SELECT * FROM wallets WHERE fav=1 OR src!='dir' OR (kind='wallet' AND closed>=20 AND dep>=1000) ORDER BY fav DESC, last DESC LIMIT ?", (CAP,)).fetchall()

    # ------------------------------------------------------------ how they play
    def refresh_history(self, w: str) -> None:
        with self.db() as c:
            old = {r["pool"]: r["closed"] for r in c.execute("SELECT pool, closed FROM results WHERE w=?", (w,))}
        changed, page = [], 1
        while page <= POOL_PAGES:                                          # most recent activity first
            got = engine.fetch("pro", f"wallets/{w}/positions/pools", status="closed", page_size=100, page=page)
            fresh = [g for g in got["data"] if old.get(g["pool_address"]) != g.get("positions_closed")]
            changed += fresh
            if page >= num(got.get("pages"), 1) or (old and not fresh):
                break
            page += 1
        # First read: spread over the wallet's whole history. Later: what is new.
        k = POOL_SAMPLE
        pick = changed if len(changed) <= k else changed[:k] if old else [changed[i * len(changed) // k] for i in range(k)]
        rows = []
        for g in pick:
            for p in engine.fetch("pro", f"wallets/{w}/positions/pools/{g['pool_address']}", status="closed", page_size=100)["data"]:
                s, pnl, a, b = shape(p), num(p.get("pnl_usd")), num(p.get("created_at")), num(p.get("closed_at"))
                if s and a and b and s["dep"] >= 5 and sane(pnl, s["dep"]):
                    rows.append((p["position_address"], w, g["pool_address"], a, b, s["dep"], pnl, engine._usd(p.get("all_time_fees")), s["depth"], s["n"], s["quote"]))
        with self.db(True) as c:
            c.executemany("REPLACE INTO results VALUES(?,?,?,?,?,?,?)", [(w, g["pool_address"], g.get("positions_closed"), num(g.get("pnl_usd")), engine._usd(g.get("all_time_deposits")),
                                                                         engine._usd(g.get("all_time_fees")), num(g.get("last_activity_at"), 0.0)) for g in changed])
            c.executemany("REPLACE INTO pos VALUES(?,?,?,?,?,?,?,?,?,?,?)", rows)
            res = [tuple(r) for r in c.execute("SELECT pnl,dep,fees,closed FROM results WHERE w=?", (w,))]
            last = c.execute("SELECT max(last) FROM results WHERE w=?", (w,)).fetchone()[0] or 0
            prof = profile(res, self.positions(c, "WHERE pos.w=?", (w,)))
            c.execute("INSERT INTO wallets(w,src) VALUES(?,'manual') ON CONFLICT(w) DO NOTHING", (w,))
            c.execute("UPDATE wallets SET profile=?, hist_at=?, closed=max(closed,?), last=max(last,?) WHERE w=?", (json.dumps(prof), self.clock(), prof["positions"], last, w))

    @staticmethod
    def positions(c, where: str = "", args=()) -> list[dict]:
        rows = c.execute("SELECT pos.*, pools.name, pools.created, pools.fee AS poolFee, coalesce(pools.major,0) AS major FROM pos LEFT JOIN pools ON pools.pool=pos.pool " + where, args)
        return [{**dict(r), "hold": (r["closed"] - r["opened"]) / 60, "age": max(0.0, (r["opened"] - r["created"]) / 3600) if r["created"] else None} for r in rows]

    # ------------------------------------------------------------ what they hold now
    def refresh_live(self, w: str) -> None:
        got = engine.fetch("pro", f"wallets/{w}/positions/pools", status="open", page_size=100)
        with self.db() as c:
            names = {r["pool"]: r["name"] for r in c.execute("SELECT pool,name FROM pools")} if got["data"] else {}
        rows = []
        for g in got["data"][:10]:
            coin_y = g["token_y"] not in engine.QUOTES and g["token_x"] in engine.QUOTES
            coin = g["token_y"] if coin_y else g["token_x"]
            group = {**g, "inverted": coin_y, "symbol": names.get(g["pool_address"]) or f"{coin[:4]}…{coin[-4:]}"}
            for p in engine.fetch("pro", f"wallets/{w}/positions/pools/{g['pool_address']}", status="open", page_size=100)["data"]:
                s = shape(p) or {}
                rows.append({**engine._position(p, group), "wallet": w, "pool": g["pool_address"], "depth": s.get("depth"), "quoteShare": s.get("quote")})
        self.live[w] = {"t": self.clock(), "rows": rows, "more": len(got["data"]) > 10}


def read_directory() -> dict:
    if ta_range.offline():
        raise engine.ProError("Mode offline: daftar wallet nggak diambil.")
    return http_json(DIRECTORY, timeout=30)


def rpc(method: str, params: list):
    if ta_range.offline():
        raise engine.ProError("Mode offline: chain nggak dibaca.")
    try:
        got = http_json(engine.rpc_url(), body={"jsonrpc": "2.0", "id": 1, "method": method, "params": params}, timeout=10)
    except engine.urllib.error.HTTPError as exc:
        if exc.code == 429:
            raise ta_range.RateLimited() from None
        raise engine.ProError(f"RPC Solana jawab error {exc.code}.") from None
    if got.get("result") is None:
        raise engine.ProError("RPC Solana nggak ngasih jawaban.")
    return got["result"]


# ---------------------------------------------------------------- background work ----
def _many(store: Store, work, wallets: list[str]) -> None:
    """Runs `work` for each wallet, a few at a time. One bad wallet is skipped; a rate limit stops everyone for a minute."""
    def one(w):
        if store.blocked > store.clock():
            return
        try:
            work(w)
        except ta_range.RateLimited:
            store.blocked, store.problem = store.clock() + 60, "API Meteora lagi membatasi request, dilanjutin sebentar lagi."
        except Exception as exc:
            store.problem = engine.reason(exc)
            with store.db(True) as c:                                      # not again right away
                c.execute("UPDATE wallets SET hist_at=max(hist_at,?) WHERE w=?", (store.clock() - HIST_EVERY + 900, w))
            if work == store.refresh_live:
                store.live[w] = {**store.live.get(w, {"rows": [], "more": False}), "t": store.clock(), "failed": True}
        else:
            store.problem = None
    with ThreadPoolExecutor(WORKERS) as pool:
        list(pool.map(one, wallets))


def due_history(store: Store, rows) -> list[str]:
    now = store.clock()
    return [r["w"] for r in rows if not r["hist_at"] or (now - r["hist_at"] > HIST_EVERY and (r["fav"] or not r["profile"] or r["last"] > r["hist_at"] - 2 * DIR_EVERY))]


def step(store: Store, call=rpc) -> float:
    """One round. Returns how long to wait before the next one."""
    if not store.started:
        return 3600
    now = store.clock()
    if now < store.blocked:
        return store.blocked - now
    watched, at = now - store.watched < WATCH_FOR, store.kv("at", {})

    def every(key, seconds, work):
        if now - at.get(key, 0) < seconds:
            return
        at[key] = now
        try:
            work()
        except Exception as exc:
            at[key] = now - seconds + min(seconds, 300)                    # again in 5 minutes
            store.problem = engine.reason(exc)
        store.put(at=at)
    every("dir", DIR_EVERY, store.refresh_directory)
    every("pools", DIR_EVERY, store.refresh_pools)
    every("chain", CHAIN_EVERY if watched else CHAIN_IDLE, lambda: store.discover(call))
    rows, stale = store.tracked(), []
    if watched:
        age = lambda w: now - store.live.get(w, {"t": 0})["t"]  # noqa: E731
        stale = [r["w"] for r in rows if age(r["w"]) >= (FAV_LIVE if r["fav"] else LIVE_EVERY)]
        _many(store, store.refresh_live, stale[:60])                       # small rounds, so favourites get their turn every minute
    todo = due_history(store, rows)
    _many(store, store.refresh_history, todo[:16])
    return 1 if len(todo) > 16 or len(stale) > 60 else 15 if watched else 300


# ---------------------------------------------------------------- what the page asks for ----
def status(store: Store, rows=None) -> dict:
    rows = store.tracked() if rows is None else rows
    done, at = sum(r["profile"] is not None for r in rows), store.kv("at", {})
    with store.db() as c:
        known = c.execute("SELECT count(*) FROM wallets").fetchone()[0]
        chain = c.execute("SELECT count(*) FROM wallets WHERE src='chain'").fetchone()[0]
        access = c.execute("SELECT count(*) FROM wallets WHERE wl=1").fetchone()[0]
    return {"known": known, "access": access, "fromChain": chain, "tracked": len(rows), "analysed": done, "directoryMade": store.kv("dirMade"), "directoryAt": at.get("dir"),
            "problem": store.problem, "offline": ta_range.offline(), "t": store.clock()}


SORTS = {"pnl": ("pnl", -1), "win": ("win", -1), "roi": ("roi", -1), "positions": ("positions", -1), "worst": ("worstPct", -1), "last": (None, -1)}


def listing(store: Store, args: dict) -> dict:
    sort, group, n = args.get("sort") or "pnl", args.get("group") or "all", int(num(args.get("n"), 50))
    if sort not in SORTS:
        raise engine.ProError("Urutan nggak dikenal.")
    q = str(args.get("q") or "").strip()[:44]
    with store.db() as c:
        rows = c.execute("SELECT * FROM wallets").fetchall()
    out = []
    for r in rows:
        p, live = json.loads(r["profile"]) if r["profile"] else None, store.live.get(r["w"])
        holds = len(live["rows"]) if live else None
        keep = {"all": True, "good": bool(p) and p["label"] == "good", "bad": bool(p) and p["label"] == "bad", "fav": bool(r["fav"]), "open": bool(holds), "access": r["wl"] == 1}.get(group)
        if keep is None:
            raise engine.ProError("Kelompok nggak dikenal.")
        if keep and q.lower() in r["w"].lower():
            out.append({"wallet": r["w"], "access": None if r["wl"] is None else bool(r["wl"]), "fav": bool(r["fav"]), "source": r["src"], "program": r["kind"] == "program",
                        "closed": r["closed"], "last": r["last"] or None, "open": holds, "profile": p})
    key, way = SORTS[sort]
    value = lambda r: r["last"] if key is None else (r["profile"] or {}).get(key)  # noqa: E731
    out.sort(key=lambda r: (value(r) is None, way * (value(r) or 0), -r["closed"]))
    return {"rows": out[:max(1, min(n, 2000))], "total": len(out), "status": status(store)}


def now_open(store: Store) -> dict:
    rows = store.tracked()
    label = {r["w"]: (json.loads(r["profile"])["label"] if r["profile"] else None) for r in rows}
    fav = {r["w"] for r in rows if r["fav"]}
    read = [store.live[w] for w in label if w in store.live]
    held = [{**p, "label": label[p["wallet"]], "fav": p["wallet"] in fav} for live in read for p in live["rows"]]
    by = defaultdict(list)
    for p in held:
        by[p["pool"]].append(p)
    pools = []
    for pool, ps in by.items():
        who = {p["wallet"] for p in ps}
        pools.append({"pool": pool, "symbol": ps[0]["symbol"], "wallets": len(who), "good": sum(label[w] == "good" for w in who), "positions": len(ps), "valueUsd": sum(p["valueUsd"] or 0 for p in ps),
                      "depth": median(p["depth"] for p in ps), "inRange": sum(p["inRange"] for p in ps)})
    pools.sort(key=lambda p: (-p["good"], -p["wallets"], -p["valueUsd"]))
    held.sort(key=lambda p: (not p["fav"], p["label"] != "good", -(p["openedAt"] or 0)))
    return {"rows": held[:200], "total": len(held), "pools": pools[:15], "read": len(read), "oldest": min((x["t"] for x in read), default=None),
            "failed": sum(bool(x.get("failed")) for x in read), "status": status(store, rows)}


COMPARE = ("size", "hold", "depth", "slices", "poolAge", "quoteOnly", "posWin", "worstPct", "roi", "win", "pnl")


def stats(store: Store, days: int) -> dict:
    if days not in (0, 7):
        raise engine.ProError("Periode nggak dikenal.")
    hit = store.cache.get(days)
    if hit and store.clock() - hit["t"] < 60:
        return hit
    with store.db() as c:
        pos = [p for p in store.positions(c, "WHERE pos.closed>=?", (store.clock() - days * 86400 if days else 0,)) if not p["major"]]
        profs = [json.loads(r["profile"]) for r in c.execute("SELECT profile FROM wallets WHERE profile IS NOT NULL")]
    groups = {k: [p for p in profs if p["label"] == k and p["sample"] >= MIN_POSITIONS] for k in ("good", "bad")}
    heavy = [p for p in pos if p["pnl"] / p["dep"] <= -0.10]
    out = {"t": store.clock(), "days": days, "positions": len(pos), "wallets": len({p["w"] for p in pos}), "pnlUsd": sum(p["pnl"] for p in pos), "cuts": cuts(pos),
           "heavy": {"n": len(heavy), "pct": len(heavy) / len(pos) * 100 if pos else None, "usd": sum(p["pnl"] for p in heavy)},
           "labels": {k: sum(p["label"] == k for p in profs) for k in ("good", "mixed", "bad", "few")},
           "compare": {k: {"n": len(v), **{f: median(p.get(f) for p in v) for f in COMPARE}} for k, v in groups.items()}, "status": status(store)}
    store.cache[days] = out
    return out


def one(store: Store, wallet: str, force: bool = False) -> dict:
    w, notes = engine.address(wallet), []
    with store.db() as c:
        row = c.execute("SELECT * FROM wallets WHERE w=?", (w,)).fetchone()
    now = store.clock()
    for old, work, what in ((row["hist_at"] if row else 0, store.refresh_history, "Riwayat"), (store.live.get(w, {"t": 0})["t"], store.refresh_live, "Posisi terbuka")):
        if force or now - old > (600 if work == store.refresh_history else 45):
            try:
                work(w)
            except Exception as exc:
                notes.append(f"{what} nggak ke-refresh: {engine.reason(exc)}")
    with store.db() as c:
        row = c.execute("SELECT * FROM wallets WHERE w=?", (w,)).fetchone()
        recent = store.positions(c, "WHERE pos.w=? ORDER BY pos.closed DESC LIMIT 30", (w,))
    if not row:
        raise engine.ProError(notes[0] if notes else "Wallet ini belum kebaca.")
    live = store.live.get(w)
    return {"wallet": w, "access": None if row["wl"] is None else bool(row["wl"]), "fav": bool(row["fav"]), "source": row["src"], "last": row["last"] or None, "url": engine.SOLSCAN + w,
            "profile": json.loads(row["profile"]) if row["profile"] else None, "open": live["rows"] if live else None, "openMore": bool(live and live["more"]), "notes": notes, "t": now,
            "recent": [{"id": p["id"], "pool": p["pool"], "symbol": p["name"] or p["pool"][:4] + "…" + p["pool"][-4:], "closedAt": p["closed"], "hold": p["hold"], "depth": p["depth"], "slices": p["n"],
                        "quoteShare": p["quote"], "depositUsd": p["dep"], "feesUsd": p["fee"], "pnlUsd": p["pnl"], "pnlPct": p["pnl"] / p["dep"] * 100, "poolAge": p["age"]} for p in recent]}


def favourite(store: Store, wallet: str, on: bool) -> dict:
    w = engine.address(wallet)
    with store.db(True) as c:
        c.execute("INSERT INTO wallets(w,src,fav) VALUES(?,'manual',?) ON CONFLICT(w) DO UPDATE SET fav=excluded.fav", (w, int(on)))
    store.wake.set()
    return {"wallet": w, "fav": on}


_LOCK = threading.Lock()
_SLOT: dict = {}


def store_for(data: Path) -> Store:
    folder = Path(data) / "dlmm_pro"
    with _LOCK:
        if _SLOT.get("dir") != folder:
            _SLOT.update(dir=folder, store=Store(folder))
        return _SLOT["store"]


def handle(method: str, path: str, args: dict, data: Path) -> dict | None:
    """Answers /api/pro/wallet*, or None for a path that isn't here."""
    store = store_for(data)
    views = {"/api/pro/wallets": lambda: listing(store, args), "/api/pro/wallets/live": lambda: now_open(store),
             "/api/pro/wallets/stats": lambda: stats(store, int(num(args.get("days"), 0))), "/api/pro/wallet": lambda: one(store, args.get("wallet"), args.get("force") in ("1", True))}
    if method == "GET" and path in views:
        store.look()
        return {"ok": True, **views[path]()}
    if method == "POST" and path == "/api/pro/wallets/fav":
        return {"ok": True, **favourite(store, args.get("wallet"), args.get("on") is True)}
    return None


def loop(data) -> None:
    """Never raises: a problem here must not touch races, trades or the other chains."""
    while True:
        wait, store = 60.0, None
        try:
            store = store_for(data())
            wait = step(store)
        except Exception as exc:
            backlog.error("wallet DLMM Pro", "solana", exc)
            print(f"[dlmm-pro] wallet step failed: {type(exc).__name__}", file=sys.stderr, flush=True)
        ev = store.wake if store else threading.Event()
        ev.wait(max(0.5, wait))
        ev.clear()

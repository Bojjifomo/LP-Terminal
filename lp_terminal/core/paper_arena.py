"""Shadow Paper Strategy Arena: your setup against five TA challengers on the same coin.

No keys, no RPC writes, no executor imports. Every strategy in a race gets the same pool, entry
candle, dollars and price path. Accounting lives in payoff.py.

State:   data/paper_arena.json            settings + open races, replaced atomically
Results: data/paper_arena_history.jsonl   one line per finished race, appended once per id
Paths:   data/position_paths.json         capped price paths of new real positions (for the journal)
"""
from __future__ import annotations

import copy
import json
import math
import os
import threading
import time
import uuid
from pathlib import Path

from . import payoff, ta_range

ORDER = ("you", "s1", "s2", "s3", "s4", "s5")
NAMES = {"you": "Setup lu", "s1": "1-Slice TA", "s2": "2-Slice TA", "s3": "3-Slice TA", "s4": "4-Slice TA", "s5": "5-Slice TA"}
CANDLE = 300
MAX_CURVE = 288
MAX_OPEN = 40
MIN_TOKENS = 8                   # below this a leaderboard gap is noise, and it says so
PENDING_MAX_SEC = 3600
DEFAULTS = {"autoShadow": True, "stopLossPct": None, "maxHoldHours": 168.0, "gas": {}}
STABLES = {"USDC", "USDT", "USDG", "USDT0", "USD1"}


# ---------------------------------------------------------------- files ----
def atomic_write(path: Path, obj) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(f"{path.name}.{uuid.uuid4().hex}.tmp")
    try:
        with tmp.open("x", encoding="utf-8") as f:
            json.dump(obj, f, separators=(",", ":"), allow_nan=False)
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp, path)
    finally:
        tmp.unlink(missing_ok=True)


def read_json(path: Path, default):
    """Missing file: default. Unreadable file: kept aside as .corrupt, never overwritten."""
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return default
    except (ValueError, OSError):
        try:
            os.replace(path, path.with_name(f"{path.name}.{int(time.time())}.corrupt"))
        except OSError:
            pass
        return default


def load_history(data_dir: Path) -> list[dict]:
    """Finished races, newest last, one per id. A half-written line is skipped."""
    out: dict[str, dict] = {}
    try:
        lines = (Path(data_dir) / "paper_arena_history.jsonl").read_text(encoding="utf-8").splitlines()
    except OSError:
        return []
    for ln in lines:
        try:
            r = json.loads(ln)
            if isinstance(r, dict) and r.get("id"):
                out.setdefault(r["id"], r)
        except ValueError:
            continue
    return list(out.values())


def thin(rows: list, cap: int, keep=None) -> list:
    """At most `cap` points: first, last and every index in `keep` survive."""
    if len(rows) <= cap:
        return rows
    must = {0, len(rows) - 1} | set(keep or ())
    room = max(1, cap - len(must))
    picked = must | {round(i * (len(rows) - 1) / (room + 1)) for i in range(1, room + 1)}
    return [rows[i] for i in sorted(picked)]


def num(v, default=None):
    try:
        x = float(v)
    except (TypeError, ValueError):
        return default
    return x if math.isfinite(x) else default


# ---------------------------------------------------------------- pool facts ----
def pool_facts(chain: str, row: dict, native_usd: float | None = None) -> dict:
    """The part of a pool row the arena needs, cleaned."""
    row = row or {}
    sym = str(row.get("quoteSymbol") or "")[:16]
    price = num(row.get("priceUsd"))
    quote = 1.0 if sym.upper() in STABLES else num(row.get("quoteUsd")) or num(row.get("solUsd"))
    cut = num(row.get("protocolCut"), payoff.DEFAULT_PROTOCOL_CUT.get(chain, 0.1))
    return {"chain": chain, "pool": str(row.get("pool") or "")[:120], "token": str(row.get("token") or "")[:120],
            "symbol": str(row.get("symbol") or "?")[:32], "quoteSymbol": sym, "quoteUsd": quote, "priceUsd": price,
            "feePct": min(20.0, max(0.0, num(row.get("lpFeePct"), 0.0))), "tvlUsd": num(row.get("tvlUsd")),
            "protocolCut": min(1.0, max(0.0, cut)), "nativeUsd": native_usd or num(row.get("solUsd")),
            "tickSpacing": int(num(row.get("tickSpacing"), 0) or 0), "binStep": int(num(row.get("binStep"), 0) or 0) or None}


def active_liquidity(chain: str, row: dict, engines_mod) -> float | None:
    """Active liquidity in entry-price units (USD), from the swap index already in memory. No RPC."""
    if chain not in ("elysium", "rh") or engines_mod is None:
        return None
    try:
        eng = engines_mod.ensure_elysium() if chain == "elysium" else engines_mod.ensure_rh()
        ix = eng.STATE["ix"]
        with ix.lock:
            last = dict(ix.pools[str(row["pool"]).lower()]["last"])
        root = int(last["sqrt"]) / 2 ** 96
        quote_is_0 = str(row["key"]["currency0"]).lower() == str(row["quote"]).lower()
        if chain == "elysium":
            from lp_terminal.adapters.elysium import chain as c
        else:
            from lp_terminal.adapters.rh import chain as c
        dec = c.DECIMALS.get(str(row["quote"]).lower())
        if dec is None or root <= 0:
            return None
        raw = int(last["liq"]) * (1 / root if quote_is_0 else root)
        px = 1.0 if str(row.get("quoteSymbol") or "").upper() in STABLES else num(row.get("quoteUsd"))
        return raw / 10 ** dec * px if px else None
    except Exception:
        return None


# ---------------------------------------------------------------- one race ----
def _setup(setup: dict | None, usd: float, grid: float, bin_step) -> list[dict] | None:
    """Your own range. `kind` ladder: distances below spot. `kind` tight: full width around spot."""
    if not setup:
        return None
    if setup.get("kind") == "tight":
        half = min(80.0, max(0.05, num(setup.get("widthPct"), 2.0) / 2))
        return ta_range.make_slices([half, -half], [1], usd, grid, bin_step)
    if setup.get("kind") == "range":                     # another wallet's range: it may start above spot, dollars split evenly
        lo, hi, n = max(-98.0, num(setup.get("lo"), -60.0)), num(setup.get("hi"), 0.0), max(1, min(12, int(num(setup.get("slices"), 1))))
        if hi <= lo:
            raise ValueError("range wallet ini nggak kebaca")
        a, b = math.log(1 + hi / 100), math.log(1 + lo / 100)
        return ta_range.make_slices([(math.exp(a + (b - a) * i / n) - 1) * 100 for i in range(n + 1)], [1] * n, usd, grid, bin_step)
    return ta_range.ladder_slices(num(setup.get("top"), 0.0), num(setup.get("bottom"), 60.0),
                                  int(num(setup.get("slices"), 5)), usd, grid=grid, bin_step=bin_step)


def strategies_for(ta: dict, facts: dict, usd: float, setup: dict | None) -> list[dict]:
    grid = ta_range.grid_ratio(facts["tickSpacing"], facts["binStep"], facts["feePct"])
    own = _setup(setup, usd, grid, facts["binStep"])
    out = [{"id": "you", "name": str(setup.get("name") or NAMES["you"])[:40], "slices": own}] if own else []
    out += ta_range.build_ladders(ta, usd, grid=grid, bin_step=facts["binStep"])
    for s in out:
        lo, hi = ta_range.envelope(s["slices"])
        opens = "tight" if s["id"] == "you" and setup.get("kind") == "tight" else ta_range.openable(s["slices"])
        s.update(loPct=round(lo, 2), hiPct=round(hi, 2), openable=opens)
    return out


def start_race(facts: dict, candles: list[dict], usd: float, t0: float, *, setup=None, source="standalone",
               link=None, settings=None, onchain_liq=None) -> dict:
    """Build a race from candles at or before t0. Nothing after the entry can influence the ranges."""
    usd = num(usd)
    if usd is None or not 1 <= usd <= 10_000_000:
        raise ValueError("modal harus antara $1 dan $10,000,000")
    past = [c for c in candles if c["t"] <= t0]
    ta = ta_range.analyze(past, t0)
    if not ta["ok"]:
        raise ValueError(ta["error"])
    settings = settings or DEFAULTS
    facts = {**facts}
    if not facts.get("quoteUsd") and facts.get("priceUsd"):
        facts["quoteUsd"] = facts["priceUsd"] / ta["spot"]
    strategies = strategies_for(ta, facts, usd, setup)
    gas = payoff.gas_table(facts["chain"], facts.get("nativeUsd"), (settings.get("gas") or {}).get(facts["chain"]))
    core = next(s for s in strategies if s["id"] == "s1")["slices"][0]
    liq = payoff.pool_density(facts["tvlUsd"], core, None if facts["binStep"] else onchain_liq)
    warn = []
    if liq is None:
        warn.append("TVL pool nggak ketahuan: fee dihitung $0.")
    if not facts.get("quoteUsd"):
        warn.append("Harga quote nggak ketahuan: fee dihitung $0.")
    race = {"id": uuid.uuid4().hex[:12], "t0": t0, "entry": ta["spot"], "capitalUsd": usd, "source": source,
            "link": link or {}, "setup": setup, "facts": facts, "ta": ta, "gas": gas, "poolLiq": liq, "warnings": warn,
            "stopLossPct": settings.get("stopLossPct"), "maxHoldHours": settings.get("maxHoldHours"),
            "lastT": (int(t0) // CANDLE) * CANDLE, "price": 1.0, "elapsedSec": 0, "strategies": strategies,
            "curve": [], "status": "open"}
    for s in strategies:
        s["entryCost"] = payoff.entry_costs(s["slices"], fee_pct=facts["feePct"], tvl_usd=facts["tvlUsd"], gas=gas)
        s.update(feesUsd=0.0, inSec=0.0, peakUsd=0.0, maxDdPct=0.0, exit=None)
        s["mark"] = _mark(race, s, 1.0)
        s["maxDdPct"] = max(0.0, -s["mark"]["netPct"])
    _point(race, t0)
    return race


def _mark(race: dict, s: dict, price: float) -> dict:
    f = race["facts"]
    return payoff.mark(s["slices"], price, s["feesUsd"], s["entryCost"], fee_pct=f["feePct"], tvl_usd=f["tvlUsd"], gas=race["gas"])


def _point(race: dict, t: float) -> None:
    race["curve"].append([int(t), round(race["price"], 6), *[round(s["mark"]["netUsd"], 3) for s in race["strategies"]]])
    if len(race["curve"]) > MAX_CURVE:
        race["curve"] = thin(race["curve"], MAX_CURVE // 2)


def advance(race: dict, candles: list[dict], now: float) -> int:
    """Play the closed candles that have not been played. Safe to call again with the same data."""
    f, played = race["facts"], 0
    for c in candles:
        if c["t"] <= race["lastT"] or c["t"] + CANDLE > now:
            continue
        end = race["t0"] + race["maxHoldHours"] * 3600 if race.get("maxHoldHours") else None
        if end and race["t0"] + race["elapsedSec"] >= end:
            break
        lo, hi, cl = (c[k] / race["entry"] for k in ("l", "h", "c"))
        gap = c["t"] - race["lastT"] - CANDLE          # no trades: price stood still
        vol = c["v"] * (f.get("quoteUsd") or 0.0)
        for s in race["strategies"]:
            if s["exit"]:
                continue
            if gap > 0:
                s["inSec"] += gap * payoff.time_in_range(s["slices"], race["price"], race["price"])
            s["inSec"] += CANDLE * payoff.time_in_range(s["slices"], lo, hi)
            s["feesUsd"] += payoff.fee_income(s["slices"], lo, hi, vol, fee_pct=f["feePct"], protocol_cut=f["protocolCut"],
                                              pool_liq=race["poolLiq"], tvl_usd=f["tvlUsd"])
            s["mark"] = _mark(race, s, cl)
            net = s["mark"]["netUsd"]
            s["peakUsd"] = max(s["peakUsd"], net)
            s["maxDdPct"] = max(s["maxDdPct"], (s["peakUsd"] - net) / race["capitalUsd"] * 100)
        race["price"], race["lastT"] = cl, c["t"]
        race["elapsedSec"] = c["t"] + CANDLE - race["t0"]
        for s in race["strategies"]:
            if not s["exit"]:
                s["heldSec"] = race["elapsedSec"]
                if race.get("stopLossPct") and s["mark"]["netPct"] <= -abs(race["stopLossPct"]):
                    s["exit"] = {"t": c["t"] + CANDLE, "reason": "stop-loss", "price": cl}
        _point(race, c["t"] + CANDLE)
        played += 1
    return played


def due_reason(race: dict, now: float) -> str | None:
    if all(s["exit"] for s in race["strategies"]):
        return "stop-loss"
    if race.get("maxHoldHours") and now - race["t0"] >= race["maxHoldHours"] * 3600 + 2 * CANDLE:
        return "max-hold"
    return None


def result_of(race: dict, reason: str, now: float) -> dict:
    """The locked, final row. All strategies close at the same mark unless stopped earlier."""
    rows = []
    for s in race["strategies"]:
        m, held = s["mark"], s.get("heldSec") or 0
        rows.append({"id": s["id"], "name": s["name"], "slices": len(s["slices"]), "loPct": s["loPct"], "hiPct": s["hiPct"],
                     "openable": s["openable"], "netUsd": round(m["netUsd"], 4), "netPct": round(m["netPct"], 4),
                     "feesUsd": round(m["feesUsd"], 4), "ilUsd": round(m["ilUsd"], 4), "gasUsd": round(m["gasUsd"], 4),
                     "swapUsd": round(m["swapUsd"], 4), "hodlUsd": round(m["hodlUsd"], 4),
                     "tirPct": round(min(1.0, s["inSec"] / held) * 100, 2) if held else 0.0,
                     "maxDdPct": round(s["maxDdPct"], 3), "exit": (s["exit"] or {}).get("reason") or reason})
    f = race["facts"]
    return {"v": 1, "paper": True, "id": race["id"], "t0": race["t0"], "t1": now, "reason": reason, "chain": f["chain"],
            "pool": f["pool"], "token": f["token"], "symbol": f["symbol"], "quoteSymbol": f["quoteSymbol"],
            "source": race["source"], "capitalUsd": race["capitalUsd"], "hours": round(race["elapsedSec"] / 3600, 3),
            "regime": race["ta"]["regime"], "strategies": rows, "curve": thin(race["curve"], 120), "price": race["price"],
            "levels": {k: race["ta"].get(k) for k in ("supportPct", "vwapPct", "resistancePct", "rationale")},
            "bands": {s["id"]: [[round((x["lo"] - 1) * 100, 2), round((x["hi"] - 1) * 100, 2), round(x["usd"], 2)] for x in s["slices"]]
                      for s in race["strategies"]}}


def summary(r: dict) -> dict:
    """A result without the chart data, for lists."""
    return {k: v for k, v in r.items() if k not in ("curve", "bands", "levels")}


# ---------------------------------------------------------------- leaderboard ----
def token_key(r: dict) -> str:
    return f"{r.get('chain') or '?'}:{r.get('token') or str(r.get('symbol') or '').upper() or r.get('pool') or '?'}"


def leaderboard(results: list[dict]) -> dict:
    """Cumulative ranking. Deltas and win rates only use races where both sides ran.
    A race of another wallet's range says nothing about yours, so it stays out."""
    results = [r for r in results if r.get("source") != "wallet"]
    rows, tokens = [], {token_key(r) for r in results}
    for sid in ORDER:
        mine = [(r, s) for r in results for s in r["strategies"] if s["id"] == sid]
        if not mine:
            continue
        cap = sum(r["capitalUsd"] for r, _ in mine)
        net, fees, il = (sum(s[k] for _, s in mine) for k in ("netUsd", "feesUsd", "ilUsd"))
        pairs = []
        for r, s in mine:
            you = next((x for x in r["strategies"] if x["id"] == "you"), None)
            if you and sid != "you":
                pairs.append((token_key(r), s["netUsd"] - you["netUsd"]))
        by_tok: dict[str, float] = {}
        for t, d in pairs:
            by_tok[t] = by_tok.get(t, 0.0) + d
        delta = sum(by_tok.values()) if pairs else None
        worst = min(delta - v for v in by_tok.values()) if len(by_tok) > 1 else None
        if sid == "you":
            verdict = "BASELINE"
        elif len(by_tok) < MIN_TOKENS:
            verdict = "DATA KURANG"
        elif delta > 0 and worst > 0:
            verdict = "UNGGUL"
        elif delta > 0:
            verdict = "SATU KOIN"           # the lead disappears without its best coin
        else:
            verdict = "KALAH"
        rows.append({"id": sid, "name": NAMES[sid], "races": len(mine), "tokens": len({token_key(r) for r, _ in mine}),
                     "netUsd": net, "netPct": net / cap * 100 if cap else 0.0, "deltaUsd": delta,
                     "deltaWithoutBestUsd": worst, "winPct": sum(d > 0 for _, d in pairs) / len(pairs) * 100 if pairs else None,
                     "feeIl": fees / abs(il) if il < -0.005 else None, "feesUsd": fees, "ilUsd": il,
                     "gasUsd": sum(s["gasUsd"] for _, s in mine), "swapUsd": sum(s["swapUsd"] for _, s in mine),
                     "tirPct": sum(s["tirPct"] for _, s in mine) / len(mine), "maxDdPct": max(s["maxDdPct"] for _, s in mine),
                     "openable": all(s["openable"] != "paper-only" for _, s in mine), "verdict": verdict})
    rows.sort(key=lambda r: -r["netUsd"])
    paired = {token_key(r) for r in results if any(s["id"] == "you" for s in r["strategies"])}
    winners = [r["name"] for r in rows if r["verdict"] == "UNGGUL"]
    if len(paired) < MIN_TOKENS:
        head = f"Belum bisa dijawab: {len(paired)}/{MIN_TOKENS} koin selesai dengan setup lu."
        state = "thin"
    elif winners:
        head, state = f"Ya, sejauh ini: {', '.join(winners)} ngalahin setup lu, juga tanpa koin terbaiknya.", "yes"
    else:
        head, state = "Belum. Nggak ada strategi yang unggul konsisten atas setup lu.", "no"
    return {"rows": rows, "races": len(results), "tokens": len(tokens), "pairedTokens": len(paired),
            "minTokens": MIN_TOKENS, "state": state, "headline": head}


# ---------------------------------------------------------------- store ----
class Arena:
    def __init__(self, data_dir: Path, feed: ta_range.CandleFeed | None = None, clock=time.time):
        self.dir, self.feed, self.clock = Path(data_dir), feed or ta_range.CandleFeed(), clock
        self.file = self.dir / "paper_arena.json"
        self.hist = self.dir / "paper_arena_history.jsonl"
        self.lock = threading.RLock()
        raw = read_json(self.file, {})
        raw = raw if isinstance(raw, dict) else {}
        self.settings = self.clean_settings(raw.get("settings") or {}, DEFAULTS)
        done = {r["id"] for r in load_history(self.dir)}
        # A crash between "append result" and "drop race" leaves both: the result wins.
        self.races = [r for r in raw.get("races") or [] if isinstance(r, dict) and r.get("id") not in done]
        self.pending = [p for p in raw.get("pending") or [] if isinstance(p, dict)]
        self.wake = threading.Event()
        self._hist_cache: tuple = (None, [])

    # -- settings
    @staticmethod
    def clean_settings(new: dict, cur: dict) -> dict:
        out = copy.deepcopy({k: cur.get(k, v) for k, v in DEFAULTS.items()})
        if "autoShadow" in new:
            if type(new["autoShadow"]) is not bool:
                raise ValueError("autoShadow harus true/false")
            out["autoShadow"] = new["autoShadow"]
        for k, lo, hi in (("stopLossPct", 0.5, 95.0), ("maxHoldHours", 0.5, 24 * 60)):
            if k in new:
                if new[k] in (None, "", 0):
                    out[k] = None
                    continue
                v = num(new[k])
                if v is None or not lo <= abs(v) <= hi:
                    raise ValueError(f"{k} harus {lo:g} sampai {hi:g}")
                out[k] = abs(v)
        for ch, tbl in (new.get("gas") or {}).items():
            if ch in ta_range.NETWORKS and isinstance(tbl, dict):
                keep = {k: num(v) for k, v in tbl.items() if k in payoff.GAS_UNITS and num(v) is not None and 0 <= num(v) <= 1000}
                out["gas"] = {**out["gas"], ch: keep}
        return out

    def set_settings(self, new: dict) -> dict:
        with self.lock:
            self.settings = self.clean_settings(new, self.settings)
            self._save()
            return copy.deepcopy(self.settings)

    def history(self) -> list[dict]:
        """Finished races, re-read only when the file changed. Treat the rows as read-only."""
        try:
            st = self.hist.stat()
            sig = (st.st_mtime_ns, st.st_size)
        except OSError:
            return []
        if self._hist_cache[0] != sig:
            self._hist_cache = (sig, load_history(self.dir))
        return self._hist_cache[1]

    def _save(self) -> None:
        atomic_write(self.file, {"v": 1, "settings": self.settings, "races": self.races, "pending": self.pending})

    # -- launching
    def launch(self, facts: dict, usd: float, *, setup=None, source="standalone", link=None, onchain_liq=None, rules=None) -> dict:
        """Queue a race at the current time. It starts as soon as its candles are cached, from the
        price at this moment, so a slow API delays the start but cannot change the entry.
        `rules` replaces stopLossPct / maxHoldHours for this race only."""
        usd = num(usd)
        if usd is None or not 1 <= usd <= 10_000_000:
            raise ValueError("modal harus antara $1 dan $10,000,000")
        if facts["chain"] not in ta_range.NETWORKS or not facts["pool"]:
            raise ValueError("pool atau chain nggak dikenal")
        _setup(setup, usd, 1.006, facts["binStep"])          # refuse a broken setup now, not later
        if not self.feed.enabled:
            raise ValueError("Mode offline: candle nggak bisa diambil, race nggak dimulai.")
        with self.lock:
            if len(self.races) + len(self.pending) >= MAX_OPEN:
                raise ValueError(f"Maksimal {MAX_OPEN} race berjalan. Tutup beberapa dulu.")
            p = {"id": uuid.uuid4().hex[:12], "facts": facts, "capitalUsd": usd, "setup": setup, "source": source,
                 "link": link or {}, "t0": self.clock(), "onchainLiq": onchain_liq, "note": "Nunggu candle…", **({"rules": rules} if rules else {})}
            self.pending.append(p)
            self._save()
        self.wake.set()
        return {"id": p["id"], "status": "pending"}

    def _activate(self, p: dict) -> None:
        f = p["facts"]
        got = self.feed.fetch(f["chain"], f["pool"], f["token"], "15m")
        err = race = None
        if got["candles"]:
            try:
                race = start_race(f, got["candles"], p["capitalUsd"], p["t0"], setup=p["setup"], source=p["source"],
                                  link=p["link"], settings={**self.settings, **(p.get("rules") or {})}, onchain_liq=p.get("onchainLiq"))
                race["id"] = p["id"]
            except ValueError as exc:
                err = str(exc)
        elif got["status"] == "empty":
            err = "Pool ini belum punya candle."
        with self.lock:
            if p not in self.pending:                          # cancelled while waiting
                return
            if race:
                self.pending.remove(p)
                self.races.append(race)
            elif err or self.clock() - p["t0"] > PENDING_MAX_SEC:
                p["note"], p["failed"] = err or "Candle nggak tersedia dalam 1 jam.", True
            else:
                p["note"] = {"rate_limited": "API candle lagi membatasi request, dicoba lagi otomatis."}.get(got["status"], "Nunggu candle…")
            self._save()

    # -- ticking
    def tick(self) -> None:
        """One pass, called from the arena thread only. A bad race never stops the others."""
        with self.lock:
            waiting, ids = [p for p in self.pending if not p.get("failed")], [r["id"] for r in self.races]
        for p in waiting:
            self._activate(p)
        for rid in ids:
            with self.lock:
                race = next((r for r in self.races if r["id"] == rid), None)
                f = race and dict(race["facts"])
            if not race:
                continue
            got = self.feed.fetch(f["chain"], f["pool"], f["token"], "5m")
            with self.lock:
                if race not in self.races:
                    continue
                now = self.clock()
                race["feedStatus"] = "stale" if got["stale"] and got["candles"] else got["status"]
                try:
                    played = advance(race, got["candles"], now)
                    race.pop("error", None)
                except Exception as exc:
                    race["error"], played = str(exc)[:160], 1
                reason = due_reason(race, now)
                if reason:
                    self._finish(race, reason)
                elif played:
                    self._save()

    # -- closing
    def _finish(self, race: dict, reason: str) -> dict:
        res = result_of(race, reason, self.clock())
        self.hist.parent.mkdir(parents=True, exist_ok=True)
        with self.hist.open("a+b") as f:
            f.seek(0, 2)
            if f.tell():                                       # never glue onto a torn last line
                f.seek(-1, 2)
                if f.read(1) != b"\n":
                    f.write(b"\n")
            f.write(json.dumps(res, separators=(",", ":"), allow_nan=False).encode() + b"\n")
            f.flush()
            os.fsync(f.fileno())
        self.races.remove(race)
        self._save()
        return res

    def close(self, rid: str, reason: str = "manual") -> dict:
        """Lock the final PnL of every strategy at the last played candle. Closing twice is a no-op."""
        with self.lock:
            race = next((r for r in self.races if r["id"] == rid), None)
            if race:
                f = race["facts"]
                got = self.feed.get(f["chain"], f["pool"], f["token"], "5m")      # cache only, never waits
                try:
                    advance(race, got["candles"], self.clock())
                except Exception as exc:
                    race["error"] = str(exc)[:160]
                return {"ok": True, "result": self._finish(race, reason)}
            wait = next((p for p in self.pending if p["id"] == rid), None)
            if wait:
                self.pending.remove(wait)
                self._save()
                return {"ok": True, "cancelled": True}
        old = next((r for r in self.history() if r["id"] == rid), None)
        return {"ok": True, "result": old, "already": True} if old else {"ok": False, "error": "Race nggak ketemu."}

    # -- auto-shadow
    def on_trade(self, chain: str, action: str, params: dict, result: dict, facts: dict | None,
                 setup: dict | None, usd: float | None, ids: list[str], onchain_liq=None) -> str:
        """React to a finished terminal action. Only a confirmed open starts a race."""
        if (not result.get("ok") or result.get("noop") or result.get("requiresAttention")
                or result.get("status") in ("partial", "confirmation_unknown")):
            return "ignored"
        source = "practice" if result.get("dryRun") else "real"
        if action in ("open", "tight-open"):
            if not self.settings["autoShadow"] or not self.feed.enabled or not facts or not usd:
                return "skipped"
            opened = [str(x) for x in result.get("positions") or []]
            self.launch(facts, usd, setup=setup, source=source, link={"ids": opened}, onchain_liq=onchain_liq)
            return "launched"
        if action not in ("close", "closeswap", "reenter", "flip"):
            return "ignored"
        same = str if chain == "solana" else (lambda x: str(x).lower())
        pool, ids = same(params.get("pool") or ""), {str(x) for x in ids}
        with self.lock:
            mine = [r for r in self.races + self.pending if r["source"] == source and r["facts"]["chain"] == chain
                    and same(r["facts"]["pool"]) == pool]
            known = [r for r in mine if ids & set(r["link"].get("ids") or [])]
            # Without matching ids only an unambiguous single race may be closed.
            unknown = [r for r in mine if not r["link"].get("ids") or not ids]
            hits = known or (unknown if len(unknown) == 1 and len(mine) == 1 else [])
            closed = [self.close(r["id"], f"posisi {action}") for r in hits]
        if action == "reenter" and hits and self.settings["autoShadow"] and facts and self.feed.enabled:
            old = hits[0]
            own = old.get("setup") or setup
            if own:
                self.launch(facts, old["capitalUsd"], setup=own, source=source,
                            link={"ids": [str(x) for x in result.get("positions") or []]}, onchain_liq=onchain_liq)
        return "closed" if closed else "no-match"

    # -- views
    def view(self) -> dict:
        with self.lock:
            races, pending = copy.deepcopy(self.races), copy.deepcopy(self.pending)
            settings = copy.deepcopy(self.settings)
        hist, now = self.history(), self.clock()
        live = [{**result_of(r, "open", now), "live": True} for r in races]
        return {"ok": True, "paper": True, "t": now, "settings": settings, "offline": not self.feed.enabled,
                "leaderboard": leaderboard(hist), "liveBoard": leaderboard(hist + live),
                "open": [{**summary(x), "feedStatus": r.get("feedStatus"), "error": r.get("error"), "lastT": r["lastT"]}
                         for x, r in zip(live, races)],
                "pending": [{k: p[k] for k in ("id", "capitalUsd", "t0", "note", "source")} | {"failed": bool(p.get("failed")),
                             "symbol": p["facts"]["symbol"], "chain": p["facts"]["chain"]} for p in pending],
                "closed": [summary(r) for r in reversed(hist[-50:])],
                "gasAssumed": {c: payoff.gas_table(c, None, settings["gas"].get(c)) for c in ta_range.NETWORKS}}

    def detail(self, rid: str) -> dict:
        with self.lock:
            race = copy.deepcopy(next((r for r in self.races if r["id"] == rid), None))
        if race:
            return {"ok": True, "race": {**result_of(race, "open", self.clock()), "live": True, "curve": race["curve"],
                                         "warnings": race["warnings"], "gas": race["gas"]}}
        old = next((r for r in self.history() if r["id"] == rid), None)
        return {"ok": True, "race": old} if old else {"ok": False, "error": "Race nggak ketemu."}


# ---------------------------------------------------------------- sample ----
def sample_candles(seed: int = 7, bars: int = 1400, t_end: float = 1_760_000_000, sec: int = 900, start: float = 1.0) -> list[dict]:
    """Deterministic made-up candles for previews and tests."""
    x, px, out = seed * 7919 % 2147483647, start, []
    t = int(t_end) // sec * sec - bars * sec
    for i in range(bars):
        x = x * 48271 % 2147483647
        u = x / 2147483647 - 0.5
        x = x * 48271 % 2147483647
        w = x / 2147483647
        o = px
        px = max(1e-6, px * math.exp(0.022 * u * math.sqrt(sec / 900) + 0.0025 * math.sin(i / 37)))
        out.append({"t": t + i * sec, "o": o, "h": max(o, px) * (1 + 0.004 * w), "l": min(o, px) * (1 - 0.004 * w),
                    "c": px, "v": 400 + 1600 * w})
    return out


def sample_results(n: int = 5) -> tuple[list[dict], dict]:
    """Races played by the real engine on made-up candles. Never written to disk."""
    out, last = [], None
    for k in range(n):
        chain = ("rh", "solana", "bnb", "elysium", "rh")[k % 5]
        facts = pool_facts(chain, {"pool": f"sample-{k}", "token": f"sample-{k}", "symbol": f"SAMPLE{k + 1}", "quoteSymbol": "USDC",
                                   "lpFeePct": 1.0, "tvlUsd": 60_000, "tickSpacing": 60, "binStep": 80 if chain == "solana" else 0})
        hist = sample_candles(seed=11 + k, bars=600)
        t0 = hist[-1]["t"] + 900
        race = start_race(facts, hist, 500, t0, setup={"kind": "ladder", "top": 0, "bottom": 30, "slices": 5}, source="sample")
        future = sample_candles(seed=101 + k, bars=288, t_end=t0 + 288 * 300 + 300, sec=300, start=hist[-1]["c"])
        advance(race, future, t0 + 400 * 300)
        race["id"] = f"sample-{k}"
        res = {**result_of(race, "sample", t0 + 86400), "sample": True}
        out.append(res)
        if last is None:
            last = {**res, "warnings": [], "gas": race["gas"]}
    return out, last


def sample_view() -> dict:
    res, detail = sample_results()
    board = leaderboard(res)
    board["headline"] = "SAMPLE: angka contoh dari candle buatan, bukan hasil trading."
    return {"ok": True, "paper": True, "sample": True, "t": res[0]["t1"], "settings": copy.deepcopy(DEFAULTS), "offline": False,
            "leaderboard": board, "liveBoard": board, "open": [], "pending": [], "closed": [summary(r) for r in res], "sampleRace": detail,
            "gasAssumed": {c: payoff.gas_table(c) for c in ta_range.NETWORKS}}


# ---------------------------------------------------------------- real price paths ----
class PathRecorder:
    """Capped [minutes held, price, PnL %] samples of real positions that were new when first seen.

    Reads portfolio snapshots the terminal already has: no request, no RPC. One point per 5 minutes
    at most, 240 per position; when full, the interval doubles and the best and worst PnL stay.
    """
    MAX_POINTS, MIN_SEC, MAX_POS, NEW_HOURS = 240, 300, 200, 1.0

    def __init__(self, data_dir: Path, clock=time.time):
        self.file, self.clock, self.lock = Path(data_dir) / "position_paths.json", clock, threading.Lock()
        raw = read_json(self.file, {})
        raw = raw if isinstance(raw, dict) else {}
        self.pos, self.seen = raw.get("pos") or {}, raw.get("seen") or {}

    def observe(self, chain: str, wallet: str, pf: dict) -> int:
        t = num((pf or {}).get("t"))
        if t is None or pf.get("partial"):
            return 0
        base = f"{chain}|{str(wallet or '').lower()}"
        added = 0
        with self.lock:
            first, known = base not in self.seen, set(self.seen.get(base) or [])
            now_ids = []
            for r in pf.get("rows") or []:
                rid, price, pct = str(r.get("id") or ""), num(r.get("price")), num(r.get("pnlPct"))
                if not rid:
                    continue
                now_ids.append(rid)
                key, held = f"{base}|{rid}", num(r.get("heldHours"))
                p = self.pos.get(key)
                if p is None:
                    new = held <= self.NEW_HOURS if held is not None else (not first and rid not in known)
                    if not new:
                        continue
                    p = self.pos[key] = {"t0": t - (held or 0) * 3600, "last": 0, "step": self.MIN_SEC, "pts": []}
                if pct is None or t - p["last"] < p["step"]:
                    continue
                p["pts"].append([round((t - p["t0"]) / 60, 1), price, round(pct, 3)])
                p["last"] = t
                added += 1
                if len(p["pts"]) > self.MAX_POINTS:
                    pn = [x[2] for x in p["pts"]]
                    p["pts"] = thin(p["pts"], self.MAX_POINTS // 2, {pn.index(min(pn)), pn.index(max(pn))})
                    p["step"] *= 2
            changed = added or self.seen.get(base) != now_ids
            self.seen[base] = now_ids
            for k in [k for k, p in self.pos.items() if self.clock() - p["last"] > 7 * 86400 and k.rsplit("|", 1)[1] not in now_ids]:
                del self.pos[k]
            while len(self.pos) > self.MAX_POS:
                del self.pos[min(self.pos, key=lambda k: self.pos[k]["last"])]
            if changed:
                atomic_write(self.file, {"v": 1, "pos": self.pos, "seen": self.seen})
        return added

    def path(self, chain: str, wallet: str, rid: str) -> list | None:
        with self.lock:
            p = self.pos.get(f"{chain}|{str(wallet or '').lower()}|{rid}")
            return [list(x) for x in p["pts"][: self.MAX_POINTS]] if p and p["pts"] else None

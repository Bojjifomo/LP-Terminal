"""HTTP side of the DLMM Pro section. web.py forwards every /api/pro/* path here and nothing else.

Paper races use the arena engine with their own files under data/dlmm_pro/, so they never mix with
the regular Solana arena. Each race also starts a twin on regular DLMM: same coin, dollars and range.
"""
from __future__ import annotations

import sys
import threading
from pathlib import Path

from lp_terminal.core import backlog, paper_arena, ta_range

from . import engine, wallets

_LOCK = threading.Lock()
_SLOT: dict = {}


def arena(data: Path) -> paper_arena.Arena:
    folder = Path(data) / "dlmm_pro"
    with _LOCK:
        if _SLOT.get("dir") != folder:
            candles = engine.Candles()
            feed = ta_range.CandleFeed(None if ta_range.offline() else candles, spacing=1.0)
            a = paper_arena.Arena(folder, feed)
            for item in a.races + a.pending:                               # races from before a restart
                candles.learn(item["facts"])
            _SLOT.update(dir=folder, arena=a, candles=candles)
        return _SLOT["arena"]


def facts_of(row: dict, sol_usd: float | None) -> dict:
    f = paper_arena.pool_facts("solana", {**row, "solUsd": sol_usd}, sol_usd)
    return {**f, "venue": row["venue"], "inverted": row["inverted"], "createdAt": row["createdAt"]}


def launch(data: Path, body: dict) -> dict:
    want, rules, row = engine.ladder(body), engine.race_rules(body), engine.pool_row(body.get("pool"))
    a = arena(data)
    sol = next((r["quoteUsd"] for r in [row, *engine.pools()["rows"]] if r["quoteSymbol"] == "SOL"), None)
    setup = {"kind": "ladder", "top": want["top"], "bottom": want["bottom"], "slices": want["slices"]}
    note, other = None, None
    try:
        other = engine.twin(row)
        note = None if other else "Koin ini nggak punya pool DLMM biasa yang sepadan, jadi jalan tanpa pembanding."
    except Exception as exc:
        note = "Pembanding DLMM biasa nggak kebaca: " + engine.reason(exc)
    main = facts_of(row, sol)
    _SLOT["candles"].learn(main)
    got = a.launch(main, want["usd"], setup=setup, source="pro", rules=rules)
    if other:
        f = facts_of(other, sol)
        _SLOT["candles"].learn(f)
        try:
            a.launch(f, want["usd"], setup=setup, source="dlmm:" + got["id"], rules=rules)
        except ValueError as exc:
            note = "Pembanding nggak dimulai: " + str(exc)
    return {"ok": True, "id": got["id"], "note": note}


def close(data: Path, rid: str) -> dict:
    a = arena(data)
    with a.lock:
        ids = [r["id"] for r in a.races + a.pending if r["id"] == rid or r["source"] == "dlmm:" + rid]
    for i in ids:
        a.close(i)
    return {"ok": bool(ids), **({} if ids else {"error": "Race nggak ketemu."})}


def _side(r: dict | None) -> dict | None:
    if not r:
        return None
    you = next((s for s in r["strategies"] if s["id"] == "you"), None)
    return you and {k: you[k] for k in ("netUsd", "netPct", "feesUsd", "ilUsd", "gasUsd", "tirPct", "exit")}


def view(data: Path) -> dict:
    a = arena(data)
    with a.lock:
        now = a.clock()
        live = [{**paper_arena.result_of(r, "open", now), "live": True, "feedStatus": r.get("feedStatus"), "error": r.get("error")} for r in a.races]
        pending = [{"id": p["id"], "source": p["source"], "symbol": p["facts"]["symbol"], "capitalUsd": p["capitalUsd"], "note": p["note"], "failed": bool(p.get("failed"))} for p in a.pending]
    done = a.history()
    by_source = {r["source"]: r for r in [*done, *live]}
    waiting = {p["source"]: p for p in pending}
    rows = []
    for r in [*live, *reversed(done[-60:])]:
        if r["source"] != "pro":
            continue
        key = "dlmm:" + r["id"]
        other, wait = by_source.get(key), waiting.get(key)
        mine, theirs = _side(r), _side(other)
        rows.append({"id": r["id"], "symbol": r["symbol"], "quoteSymbol": r["quoteSymbol"], "capitalUsd": r["capitalUsd"], "hours": r["hours"], "live": bool(r.get("live")),
                     "reason": r["reason"], "late": r.get("feedStatus") in ("stale", "rate_limited", "error"), "error": r.get("error"), "token": r["token"],
                     "pro": mine, "dlmm": theirs, "twinNote": wait["note"] if wait else None,
                     # Comparable only over the same hours.
                     "diffUsd": mine["netUsd"] - theirs["netUsd"] if mine and theirs and abs(r["hours"] - other["hours"]) <= 0.6 else None})
    finished = [r for r in rows if not r["live"] and r["diffUsd"] is not None and r["hours"] > 0]
    coins = {r["token"] for r in finished}
    need = paper_arena.MIN_TOKENS
    diff = sum(r["diffUsd"] for r in finished)
    # Without the best coin: one lucky race must not decide it.
    per = {t: sum(r["diffUsd"] for r in finished if r["token"] == t) for t in coins}
    if len(coins) < need:
        head = f"Belum bisa dijawab: baru {len(coins)} dari {need} koin yang selesai dibandingin."
    elif diff > 0 and diff - max(per.values()) > 0:
        head = "Ya, sejauh ini DLMM Pro lebih untung, juga tanpa koin terbaiknya."
    elif diff > 0:
        head = "Belum yakin: DLMM Pro cuma unggul gara-gara satu koin."
    else:
        head = "Belum. DLMM biasa masih sama bagusnya atau lebih untung."
    return {"ok": True, "paper": True, "t": now, "offline": not a.feed.enabled, "headline": head, "coins": len(coins), "need": need, "diffUsd": diff if finished else None,
            "wins": sum(r["diffUsd"] > 0 for r in finished), "finished": len(finished), "rows": rows, "pending": [p for p in pending if p["source"] == "pro"],
            "strategies": paper_arena.leaderboard([r for r in done if r["source"] == "pro"])["rows"]}


def handle(method: str, path: str, args: dict, data: Path) -> tuple[dict, int]:
    """(json, status) for one request. Never raises, so a beta API can't disturb the other chains."""
    try:
        force = args.get("force") in ("1", True)
        if path.startswith("/api/pro/wallet"):
            got = wallets.handle(method, path, args, data)
            return (got, 200) if got else ({"ok": False, "error": "not found"}, 404)
        if method == "GET":
            if path == "/api/pro/pools":
                return {"ok": True, **engine.pools(force)}, 200
            if path == "/api/pro/pool":
                return engine.detail(args.get("pool")), 200
            if path == "/api/pro/portfolio":
                wallet = args.get("wallet") or engine.wallet_from_env()
                return ({"ok": True, **engine.portfolio(wallet, force)} if wallet else {"ok": True, "needsWallet": True}), 200
            if path == "/api/pro/arena":
                return view(data), 200
        elif path == "/api/pro/simulate":
            wallet = args.get("wallet") or engine.wallet_from_env()
            if not wallet:
                raise engine.ProError("Isi dulu alamat wallet DLMM Pro.")
            return engine.simulate(wallet, args.get("pool"), args), 200
        elif path == "/api/pro/race":
            return launch(data, args), 200
        elif path == "/api/pro/race/close":
            return close(data, str(args.get("id") or "")), 200
        return {"ok": False, "error": "not found"}, 404
    except ValueError as exc:
        if isinstance(exc, engine.ProError) or path.startswith("/api/pro/race"):
            return {"ok": False, "error": str(exc)}, 200
        return _failed(path, exc)
    except Exception as exc:
        return _failed(path, exc)


def _failed(path: str, exc: Exception) -> tuple[dict, int]:
    text = engine.reason(exc)
    backlog.error("DLMM Pro " + path.rsplit("/", 1)[-1], "solana", message=f"{type(exc).__name__}: {text}")
    return {"ok": False, "error": text}, 200


def loop(data) -> None:
    """Plays the paper races and starts the wallet watcher beside them. `data` is a callable, so tests and the server share one folder setting."""
    threading.Thread(target=wallets.loop, args=(data,), daemon=True, name="dlmm-pro-wallets").start()
    while True:
        a = None
        try:
            a = arena(data())
            a.tick()
        except Exception as exc:
            backlog.error("arena DLMM Pro", "solana", exc)
            print(f"[dlmm-pro] tick failed: {type(exc).__name__}", file=sys.stderr, flush=True)
        ev = a.wake if a else threading.Event()
        ev.wait(60)
        ev.clear()

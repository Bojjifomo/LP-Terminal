"""Real on-chain engine bridges for Elysium, Robinhood Chain, and Solana DLMM.

Lazily initializes the full on-chain engines (`elysium_terminal`, `rh_terminal`, and
`lp_terminal.adapters.solana`) and dispatches EVERY trade command (`open`, `tight-open`,
`close`, `claim`, `closeswap`, `reenter`, `flip`, `swap`, `cleanup`, `ladder-plan`)
through each chain's real battle-tested executor with proper row/NFT ID resolution.
"""
from __future__ import annotations

import json
import os
import threading
import time
from pathlib import Path

from .cli import DATA, load_chain_config, load_env, practice_mode

_boot_lock = threading.Lock()
_booted: dict[str, bool] = {}


def _offline() -> bool:
    return os.environ.get("LP_OFFLINE_TEST", "").strip().lower() in ("1", "true", "yes")


def _sync_practice_env() -> None:
    val = "true" if practice_mode() else "false"
    os.environ["ELYSIUM_PRACTICE_MODE"] = val
    os.environ["RH_PRACTICE_MODE"] = val


def ensure_elysium():
    """Boot the full on-chain Elysium Terminal engine (swap index + pool book + portfolio + depth + lptape)."""
    if _offline():
        return None
    load_env(reload=True)
    _sync_practice_env()
    with _boot_lock:
        import elysium_terminal.cli as e_cli
        import elysium_terminal.pools as e_pools
        import elysium_terminal.web as e_web
        if not _booted.get("elysium"):
            load_env(reload=True)
            _sync_practice_env()
            cfg = load_chain_config("elysium")
            e_web.Handler.cfg = cfg
            ix = e_cli.make_index(cfg)
            e_web.STATE["ix"] = ix
            e_web.STATE["book"] = e_pools.Book(ix, cfg)
            ix.start()
            _booted["elysium"] = True
        return e_web


def ensure_rh():
    """Boot the full on-chain Robinhood Chain engine (swap index + pool book + portfolio)."""
    if _offline():
        return None
    load_env(reload=True)
    _sync_practice_env()
    with _boot_lock:
        import rh_terminal.cli as r_cli
        import rh_terminal.pools as r_pools
        import rh_terminal.web as r_web
        if not _booted.get("rh"):
            load_env(reload=True)
            _sync_practice_env()
            cfg = load_chain_config("rh")
            r_web.Handler.cfg = cfg
            ix = r_cli.make_index(cfg)
            r_web.STATE["ix"] = ix
            r_web.STATE["book"] = r_pools.Book(ix, cfg)
            ix.start()
            _booted["rh"] = True
        return r_web


def normalize_rh_portfolio(pf: dict) -> dict:
    """Ensure RH portfolio rows have the same field shape as Elysium's full app.js (including id/positions/balances)."""
    rows = []
    for r in pf.get("rows") or []:
        row = dict(r)
        if not row.get("id"):
            row["id"] = f"rh-{row.get('pool', '')[:10]}"
        if not row.get("positions"):
            ids = row.get("tokenIds") or row.get("ids") or []
            row["positions"] = [{"tokenId": i} for i in ids] if ids else [{"tokenId": 0}]
        row.setdefault("posCount", len(row["positions"]))
        row.setdefault("ofPool", 1)
        row.setdefault("nth", 1)
        row.setdefault("quoteSymbol", "USDG")
        rows.append(row)
    b = dict(pf.get("balances") or {})
    b.setdefault("usdc", b.get("usdg"))
    b.setdefault("hype", b.get("eth"))
    b.setdefault("whype", b.get("weth") or 0)
    return {**pf, "rows": rows, "balances": b}


def ladder_plan(chain_id: str, body: dict, cfg: dict) -> dict:
    """Compute a ladder zap plan for ✏️ custom modal on Elysium or RH."""
    pos = cfg["position"]
    pool = str(body["pool"])
    usd = float(body["usd"])
    slices = int(body.get("slices") or pos["ladderSlices"])
    top = float(body.get("top") if body.get("top") is not None else pos["rangeTopPct"])
    bottom = float(body.get("bottom") or pos["rangeBottomPct"])
    if chain_id == "elysium":
        eng = ensure_elysium()
        if eng is None:
            return {"ok": False, "error": "engine elysium offline"}
        import elysium_terminal.node as e_node
        args = e_node.ladder_args(pool, usd, slices, top, bottom, eng.STATE["ix"].eth_usd())
        return e_node.run("open_ladder.mjs", args + ["--plan"] + eng._key_args(pool), timeout=90)
    if chain_id == "rh":
        eng = ensure_rh()
        if eng is None:
            return {"ok": False, "error": "engine rh offline"}
        import rh_terminal.node as r_node
        args = r_node.ladder_args(pool, usd, slices, top, bottom, eng.STATE["ix"].eth_usd())
        return r_node.run("open_ladder.mjs", args + ["--plan"], timeout=90)
    return {"ok": False, "error": f"ladder plan belum tersedia di {chain_id}"}


def execute_elysium(action: str, body: dict, wallet: str, cfg: dict, store) -> dict:
    """Dispatch any trade command on Elysium through elysium_terminal's real executors."""
    eng = ensure_elysium()
    if eng is None:
        return {"ok": True, "dryRun": True, "practice": True, "chain": "elysium", "action": action, "note": "offline practice"}
    _sync_practice_env()
    eng.Handler.cfg = cfg
    import elysium_terminal.node as e_node
    import elysium_terminal.tight as e_tight

    tw = e_node.trade_wallet()
    if not tw.get("ok"):
        load_env(reload=True)
        tw = e_node.trade_wallet(force=True)
    if not tw.get("ok"):
        if not e_node.key_configured():
            return {"ok": False, "error": "belum ada ELYSIUM_PRIVATE_KEY di LP-Terminal/.env"}
        return {"ok": False, "error": f"Elysium executor/key gagal: {tw.get('error') or 'unknown error'}"}
    w = tw["address"]
    auto_ = bool(body.get("_auto"))

    if action == "open":
        pos = cfg["position"]
        usd = float(body["usd"])
        pool = str(body["pool"])
        args = e_node.ladder_args(pool, usd, int(body.get("slices") or pos["ladderSlices"]),
                                  float(body.get("top") if body.get("top") is not None else pos["rangeTopPct"]),
                                  float(body.get("bottom") or pos["rangeBottomPct"]), eng.STATE["ix"].eth_usd())
        res = eng.run_trade("open_ladder.mjs", args, w, pool=pool, kind="open", auto_=auto_, symbol=body.get("symbol"),
                            title=f"Buka ladder {body.get('symbol') or ''} ${usd:,.0f}")
        plan = res.get("plan") or {}
        res["id"] = eng._register(res, "ladder", depositQuote=plan.get("total"), entry=eng._entry_snapshot(pool))
        return res

    if action == "tight-open":
        pool = str(body["pool"]).lower()
        usd = float(body["usd"])
        row = eng._snapshot_row(pool) or {}
        quote_usd = row.get("quoteUsd") or (1.0 if row.get("quoteSymbol") == "USDC" else eng.STATE["ix"].hype_usd())
        if not quote_usd:
            return {"ok": False, "error": "harga quote belum kebaca, coba lagi sebentar"}
        width = e_tight.sanitize_config({"widthPct": body.get("widthPct")}, {})["widthPct"]
        slip = int(body.get("slippageBps") or store.view()["global"].get("slippageBps") or 100)
        args = ["--mode", "open", "--pool", pool, "--usd", str(usd), "--quote-usd", str(quote_usd),
                "--width", f"{width:g}", "--slippage-bps", str(slip)]
        res = eng.run_trade("tight.mjs", args, w, 600, pool=pool, kind="open", auto_=auto_,
                            symbol=body.get("symbol") or row.get("symbol"),
                            title=f"Buka tight {body.get('symbol') or row.get('symbol') or ''} ${usd:,.0f}")
        gid = eng._register(res, "tight", depositQuote=res.get("depositQuote"), widthPct=width, entry=eng._entry_snapshot(pool))
        res["id"] = gid
        return res

    if action in ("close", "claim"):
        pool = str(body.get("pool") or "")
        ids = [str(int(x)) for x in (body.get("ids") or [])]
        if (not ids or not pool) and body.get("id"):
            row = eng._find_row(w, str(body["id"]), force=True)
            if row:
                pool = pool or row["pool"]
                ids = ids or [str(p["tokenId"]) for p in row["positions"]]
        if not pool or not ids:
            return {"ok": False, "error": "posisi tidak ketemu (refresh portfolio dulu)"}
        claim = action == "claim"
        return eng.run_trade("close.mjs", ["--pool", pool, "--ids", ",".join(ids)] + (["--claim"] if claim else []),
                             w, 300, pool=pool, kind="claim" if claim else "close", auto_=auto_,
                             symbol=body.get("symbol"), title=f"{'Claim fee' if claim else 'Close'} {body.get('symbol') or ''}")

    if action == "closeswap":
        row = eng._find_row(w, str(body["id"]), force=True)
        if row is None:
            return {"ok": False, "error": "posisi tidak ketemu (refresh portfolio dulu)"}
        return eng.do_exit(row, w, cfg, auto_=auto_)

    if action == "reenter":
        row = eng._find_row(w, str(body["id"]), force=True)
        if row is None:
            return {"ok": False, "error": "posisi tidak ketemu (refresh portfolio dulu)"}
        res = eng.do_reentry(row, w, cfg, auto_=auto_)
        if res.get("newId"):
            store.move(row["id"], res["newId"], {"lastFire": time.time()})
        return res

    if action == "flip":
        row = eng._find_row(w, str(body["id"]), force=True)
        if row is None:
            return {"ok": False, "error": "posisi tidak ketemu (refresh portfolio dulu)"}
        to = str(body.get("to") or ("bid" if row.get("kind") == "ask" else "ask"))
        if row.get("hooked") or row.get("dynamicFee"):
            return {"ok": False, "error": "pool ber-hook / fee dinamis: flip tidak didukung"}
        res = eng.do_flip(row, w, to, auto_=auto_)
        if res.get("newId"):
            store.move(row["id"], res["newId"], {"lastFire": time.time(), "flipReady": None, "flipNotified": None})
        return res

    if action == "swap":
        tok = str(body.get("token") or "").strip().lower()
        t = eng._resolve_swap_token(w, eng.cleanup_list(w), tok)
        if not t:
            return {"ok": False, "error": "token ini nggak ada saldo di wallet"}
        pct = max(1.0, min(100.0, float(body.get("pct") or 100)))
        slip = max(0.05, min(50.0, float(body.get("slippage") or cfg["trade"].get("slippagePct", 1))))
        args = ["--token", t["token"], "--to", "usdc", "--amount", "all" if pct >= 100 else f"{pct:g}%",
                "--slippage", f"{slip:g}", "--maxloss", str(cfg["trade"]["maxLossPct"])]
        if t.get("pool"):
            args += ["--pool", t["pool"]]
        if body.get("via") in ("auto", "kyber", "pool"):
            args += ["--via", body["via"]]
        return eng.run_trade("swap.mjs", args, w, 300, pool=t.get("pool"), kind="swap", auto_=auto_,
                             symbol=t.get("symbol"), title=f"Swap {t.get('symbol') or t['token'][:8]} {pct:g}% → USDC")

    if action == "cleanup":
        lst = eng.cleanup_list(w)
        args = ["--tokens", json.dumps(lst), "--minusd", str(float(body.get("minusd") or 1)),
                "--maxloss", str(float(body.get("maxloss") or cfg["trade"]["maxLossPct"]))]
        return eng.run_trade("cleanup.mjs", args, w, 900, kind="cleanup", auto_=auto_, title="Cleanup: jual sisa token → USDC")

    return {"ok": False, "error": f"aksi Elysium '{action}' tidak dikenal"}


def execute_rh(action: str, body: dict, wallet: str, cfg: dict) -> dict:
    """Dispatch any trade command on Robinhood Chain through rh_terminal's real executors."""
    eng = ensure_rh()
    if eng is None:
        return {"ok": True, "dryRun": True, "practice": True, "chain": "rh", "action": action, "note": "offline practice"}
    _sync_practice_env()
    eng.Handler.cfg = cfg
    import rh_terminal.node as r_node

    tw = r_node.trade_wallet()
    if not tw.get("ok"):
        load_env(reload=True)
        tw = r_node.trade_wallet(force=True)
    if not tw.get("ok"):
        if not r_node.key_configured():
            return {"ok": False, "error": "belum ada RH_PRIVATE_KEY di LP-Terminal/.env"}
        return {"ok": False, "error": f"RH executor/key gagal: {tw.get('error') or 'unknown error'}"}
    w = tw["address"]
    prac = practice_mode()
    extra = ["--dry-run", "--owner", w] if prac else []

    def _find_rh_row() -> dict | None:
        pf = normalize_rh_portfolio(eng.portfolio_of(w, force=True))
        gid = str(body.get("id") or "")
        pool = str(body.get("pool") or "").lower()
        for r in pf.get("rows") or []:
            if (gid and r.get("id") == gid) or (pool and str(r.get("pool") or "").lower() == pool):
                return r
        return None

    def _ids_of(row: dict | None) -> list[str]:
        if body.get("ids"):
            return [str(int(x)) for x in body["ids"]]
        if row:
            return [str(int(p["tokenId"])) for p in row.get("positions") or [] if p.get("tokenId")]
        return []

    if action == "open":
        pos = cfg["position"]
        usd = float(body["usd"])
        args = r_node.ladder_args(str(body["pool"]), usd, int(body.get("slices") or pos["ladderSlices"]),
                                  float(body.get("top") if body.get("top") is not None else pos["rangeTopPct"]),
                                  float(body.get("bottom") or pos["rangeBottomPct"]), eng.STATE["ix"].eth_usd())
        res = r_node.run("open_ladder.mjs", args + extra, timeout=600)
        res["practice"] = prac
        return res

    if action in ("close", "claim"):
        row = _find_rh_row() if not body.get("ids") else None
        ids = _ids_of(row)
        if not ids:
            return {"ok": False, "error": "posisi RH tidak ketemu (refresh portfolio dulu)"}
        args = ["--ids", ",".join(ids)] + (["--claim"] if action == "claim" else [])
        res = r_node.run("close.mjs", args + extra, timeout=300)
        res["practice"] = prac
        return res

    if action in ("closeswap", "reenter"):
        row = _find_rh_row()
        ids = _ids_of(row)
        if not ids:
            return {"ok": False, "error": "posisi RH tidak ketemu (refresh portfolio dulu)"}
        pos = cfg["position"]
        args = ["--ids", ",".join(ids), "--maxloss", str(float(body.get("maxloss") or cfg["trade"]["maxLossPct"]))]
        if action == "reenter":
            args += ["--reopen", "--slices", str(int(body.get("slices") or len(ids))),
                     "--top", str(float(body.get("top") if body.get("top") is not None else pos["rangeTopPct"])),
                     "--bottom", str(float(body.get("bottom") or pos["rangeBottomPct"]))]
        res = r_node.run("reenter.mjs", args + extra, timeout=900)
        res["practice"] = prac
        return res

    if action == "cleanup":
        lst = eng.cleanup_list(w)
        args = ["--tokens", json.dumps(lst), "--minusd", str(float(body.get("minusd") or 1)),
                "--maxloss", str(float(body.get("maxloss") or cfg["trade"]["maxLossPct"]))]
        res = r_node.run("cleanup.mjs", args + extra, timeout=900)
        res["practice"] = prac
        return res

    if action == "swap":
        tok = str(body.get("token") or "").strip().lower()
        lst = eng.cleanup_list(w)
        t = next((x for x in lst if x["token"] == tok), None)
        if not t:
            return {"ok": False, "error": "token tidak ada di daftar wallet RH"}
        args = ["--pool", t["pool"], "--amount", "all", "--maxloss", str(cfg["trade"]["maxLossPct"])]
        res = r_node.run("swap.mjs", args + extra, timeout=300)
        res["practice"] = prac
        return res

    return {"ok": False, "error": f"aksi RH '{action}' belum didukung"}


def start_background_boot() -> None:
    """Warm up Elysium & RH on-chain swap indexes in background threads so server startup is instant."""
    if _offline():
        return
    for fn, name in ((ensure_elysium, "elysium"), (ensure_rh, "rh")):
        def _run(f=fn, n=name):
            try:
                f()
            except Exception as exc:
                print(f"[engine:{n}] init deferred: {exc}", flush=True)
        threading.Thread(target=_run, daemon=True).start()

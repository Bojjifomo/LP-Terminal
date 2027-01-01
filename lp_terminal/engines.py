"""Real on-chain engine bridges for Elysium, Robinhood Chain, and Solana DLMM.

Lazily initializes the full on-chain engines (`lp_terminal.adapters.elysium`, `lp_terminal.adapters.rh`, and
`lp_terminal.adapters.solana`) and dispatches EVERY trade command (`open`, `tight-open`,
`close`, `claim`, `closeswap`, `reenter`, `flip`, `swap`, `cleanup`, `ladder-plan`)
through each chain's real battle-tested executor with proper row/NFT ID resolution.
"""
from __future__ import annotations

import json
import os
import sys
import threading
import time
from pathlib import Path

from .cli import DATA, load_chain_config, load_env, practice_mode

_boot_lock = threading.Lock()
_booted: dict[str, bool] = {}


def _offline() -> bool:
    return any(os.environ.get(k, "").strip().lower() in ("1", "true", "yes") for k in ("LP_OFFLINE_TEST","LP_OFFLINE"))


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
        from .adapters.elysium import engine as e_eng
        if not _booted.get("elysium"):
            load_env(reload=True)
            _sync_practice_env()
            cfg = load_chain_config("elysium")
            e_eng.boot(cfg).start()
            _booted["elysium"] = True
        return e_eng


def ensure_rh():
    """Boot the full on-chain Robinhood Chain engine (swap index + pool book + portfolio)."""
    if _offline():
        return None
    load_env(reload=True)
    _sync_practice_env()
    with _boot_lock:
        from .adapters.rh import engine as r_eng
        if not _booted.get("rh"):
            load_env(reload=True)
            _sync_practice_env()
            cfg = load_chain_config("rh")
            r_eng.boot(cfg).start()
            _booted["rh"] = True
        return r_eng


def _rh_flips_path() -> Path:
    return DATA / "rh" / "flips.json"


def _load_rh_flips() -> dict:
    p = _rh_flips_path()
    if p.is_file():
        try:
            d = json.loads(p.read_text())
            if isinstance(d, dict):
                return d
        except Exception:
            pass
    return {}


def _save_rh_flips(flips: dict) -> None:
    p = _rh_flips_path()
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(json.dumps(flips, indent=2))


def record_rh_flip(positions: list[str], kind: str, deposit_usd: float | None) -> None:
    if not positions:
        return
    flips = _load_rh_flips()
    entry = {"kind": kind, "depositUsd": round(float(deposit_usd), 2) if deposit_usd else None, "t": time.time(), "proven": True}
    for pid in positions:
        flips[str(pid)] = entry
    _save_rh_flips(flips)


_RH_MINT_SIDE: dict[tuple, bool | None] = {}


def _rh_minted_as_ask(row: dict) -> bool | None:
    """Were these positions minted with only the token in them? Read from the pool's price at the mint. None = not known."""
    pos, side = row.get("positions") or [], row.get("quoteSide")
    key = tuple(sorted(str(p.get("tokenId")) for p in pos))
    if key in _RH_MINT_SIDE:
        return _RH_MINT_SIDE[key]
    if not pos or side not in (0, 1) or _offline() or not all(p.get("mintBlock") for p in pos):
        return None
    try:
        from .adapters.rh import chain
        ticks = {}
        for block in {int(p["mintBlock"]) for p in pos}:
            # right before and right after the mint: a price that crossed the range in that very block proves nothing
            got = [chain.decode_slot0(chain.eth_call(chain.STATE_VIEW, chain.SEL["getSlot0"] + row["pool"][2:], hex(b)))
                   for b in (block - 1, block)]
            ticks[block] = [s["tick"] for s in got if s]
        token_only = [t < p["tickLower"] if side == 1 else t >= p["tickUpper"] for p in pos for t in ticks[int(p["mintBlock"])]]
        known = all(len(t) == 2 for t in ticks.values())
        said = True if known and all(token_only) else False if known and not any(token_only) else None
    except Exception:
        said = None                              # asked again at the next read
        _RH_MINT_FAILS[key] = _RH_MINT_FAILS.get(key, 0) + 1
        if _RH_MINT_FAILS[key] < 3:
            return None
    _RH_MINT_SIDE[key] = said
    return said


_RH_MINT_FAILS: dict[tuple, int] = {}


def _rh_claims_path() -> Path:
    return DATA / "rh" / "claims.json"


def _load_rh_claims() -> dict:
    try:
        d = json.loads(_rh_claims_path().read_text())
        return d if isinstance(d, dict) else {}
    except (OSError, ValueError):
        return {}


def _rh_claim_usd(row: dict | None, received: dict | None, eth_usd: float | None) -> float | None:
    """Dollars in one claim: what the receipt says arrived, at the prices of the row."""
    if not row or not received:
        return None
    from .adapters.rh import chain
    low = {str(k).lower(): int(v) for k, v in received.items()}
    quote, token = str(row.get("quote") or "").lower(), str(row.get("token") or "").lower()
    q_usd = 1.0 if quote == chain.USDG else eth_usd
    q_raw, t_raw = low.get(quote, 0), low.get(token, 0)
    if q_raw and not q_usd or t_raw and not row.get("tokenUsd"):
        return None
    usd = q_raw / 10 ** chain.DECIMALS.get(quote, 18) * (q_usd or 0) + t_raw / 10 ** int(row.get("decimals") or 18) * float(row.get("tokenUsd") or 0)
    return round(usd, 4) if usd > 0 else None


def record_rh_claim(ids: list[str], usd: float | None) -> None:
    if not ids or not usd or usd <= 0:
        return
    d = _load_rh_claims()
    for pid in ids:
        d[str(pid)] = round(float(d.get(str(pid)) or 0) + usd / len(ids), 4)
    p = _rh_claims_path()
    p.parent.mkdir(parents=True, exist_ok=True)
    tmp = p.with_suffix(".tmp")
    tmp.write_text(json.dumps(d))
    tmp.replace(p)


def normalize_rh_portfolio(pf: dict) -> dict:
    """Ensure RH portfolio rows match Elysium's full app.js shape and fix post-flip Ask deposit/PnL."""
    flips = _load_rh_flips()
    claims = _load_rh_claims()
    flips_dirty = False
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

        pos_ids = [str(p.get("tokenId")) for p in row["positions"] if p.get("tokenId")]
        meta = next((flips[pid] for pid in pos_ids if pid in flips), None)
        # Auto-detect freshly flipped Ask position (token-only minted below range) if not yet recorded
        # by hand or on the phone. A ladder that fell through its range looks the same, so the chain has to
        # prove it: a guess here would hide a real loss from the stop loss.
        if meta is not None and meta.get("kind") == "ask" and not meta.get("proven") and _rh_minted_as_ask(row) is False:
            for pid in pos_ids:                  # an old guess that was wrong
                flips.pop(pid, None)
            meta, flips_dirty = None, True
        val = float(row.get("valueUsd") or 0)
        dep = float(row.get("depositUsd") or 0)
        held_h = row.get("heldHours")
        if (meta is None and pos_ids and row.get("state") == "below"
                and float(row.get("amountQuote") or 0) == 0 and float(row.get("amountToken") or 0) > 0
                and held_h is not None and float(held_h) < 1.0 and val > 0 and dep > val * 1.25
                and _rh_minted_as_ask(row) is True):
            meta = {"kind": "ask", "depositUsd": round(val, 2), "t": time.time(), "proven": True}
            for pid in pos_ids:
                flips[pid] = meta
            flips_dirty = True

        # Claimed fees left the position but were earned by it: without them every claim reads as a loss.
        claimed = round(sum(float(claims.get(pid) or 0) for pid in pos_ids), 2)
        if claimed:
            row["claimedUsd"] = claimed
            if row.get("pnlUsd") is not None:
                row["pnlUsd"] = row["pnlUsd"] + claimed
                row["pnlPct"] = row["pnlUsd"] / dep * 100 if dep else None

        if meta:
            row["kind"] = meta.get("kind") or row.get("kind")
            if meta.get("depositUsd"):
                new_dep = float(meta["depositUsd"])
                fees = float(row.get("feesUsd") or 0)
                pnl = round(val + fees + claimed - new_dep, 2)
                row["depositUsd"] = round(new_dep, 2)
                row["pnlUsd"] = pnl
                row["pnlPct"] = round(pnl / new_dep * 100, 2) if new_dep else 0.0
            if row.get("kind") == "ask":
                # Strip false "below range / converted" and stale PnL alerts for Ask positions
                evs = [e for e in (row.get("events") or []) if e.get("rule") not in ("converted", "bottomThird", "pnl")]
                if row.get("pnlPct") is not None and row["pnlPct"] <= -10:
                    evs.append({"kind": "alert", "rule": "pnl", "msg": f"PnL {row['pnlPct']:+.1f}% ≤ -10%"})
                row["events"] = evs
        if row.get("abovePct") is None and row.get("state") == "above":
            px = row.get("priceUsd") if row.get("priceUsd") is not None else row.get("price")
            rmax = row.get("rangeMax")
            if px is not None and rmax is not None and float(rmax) > 0:
                row["abovePct"] = round((float(px) - float(rmax)) / float(rmax) * 100.0, 2)
            elif row.get("mcapUsd") is not None and row.get("capHi") is not None and float(row["capHi"]) > 0:
                row["abovePct"] = round((float(row["mcapUsd"]) - float(row["capHi"])) / float(row["capHi"]) * 100.0, 2)
        rows.append(row)

    if flips_dirty:
        _save_rh_flips(flips)

    b = dict(pf.get("balances") or {})
    b.setdefault("usdc", b.get("usdg"))
    b.setdefault("hype", b.get("eth"))
    b.setdefault("whype", b.get("weth") or 0)
    tot_val = round(sum(float(r.get("valueUsd") or 0) for r in rows), 2)
    tot_fees = round(sum(float(r.get("feesUsd") or 0) for r in rows), 2)
    tot_dep = round(sum(float(r.get("depositUsd") or 0) for r in rows), 2)
    tot_pnl = round(sum(float(r.get("pnlUsd") or 0) for r in rows), 2)
    return {
        **pf, "rows": rows, "balances": b,
        "valueUsd": tot_val if rows else pf.get("valueUsd"),
        "feesUsd": tot_fees if rows else pf.get("feesUsd"),
        "depositUsd": tot_dep if rows else pf.get("depositUsd"),
        "pnlUsd": tot_pnl if rows else pf.get("pnlUsd"),
    }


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
        from .adapters.elysium import node as e_node
        args = e_node.ladder_args(pool, usd, slices, top, bottom, eng.STATE["ix"].eth_usd())
        return e_node.run("open_ladder.mjs", args + ["--plan"] + eng._key_args(pool), timeout=90)
    if chain_id == "rh":
        eng = ensure_rh()
        if eng is None:
            return {"ok": False, "error": "engine rh offline"}
        from .adapters.rh import node as r_node
        args = r_node.ladder_args(pool, usd, slices, top, bottom, eng.STATE["ix"].eth_usd())
        return r_node.run("open_ladder.mjs", args + ["--plan"], timeout=90)
    if chain_id == "solana":
        sol, _ = ensure_solana()
        if sol is None:
            return {"ok": False, "error": "engine solana offline"}
        from .adapters.solana import node as d_node
        sol_usd = None if body.get("sol") else _sol_usd_now()
        if not body.get("sol") and not sol_usd:
            return _unsent(NO_SOL_PRICE)
        sol_amt = float(body.get("sol") or (usd / sol_usd))
        args = d_node.ladder_args(pool, sol_amt, slices, abs(bottom), top, str(body.get("strategy") or "spot"))
        return d_node.run("open_ladder.mjs", args + ["--plan"], timeout=90)
    if chain_id == "bnb":
        if _offline():
            return {"ok": False, "error": "engine bnb offline"}
        return _run_bnb_node(["--action", "plan", "--pool", pool, "--usd", str(usd),
                              "--slices", str(slices), "--top", str(_bnb_top(top)), "--bottom", str(abs(bottom))], timeout=60)
    if chain_id in ("ink", "xlayer"):
        from importlib import import_module
        return import_module(chain_id + "_terminal.engine").plan({"pool": pool, "usd": usd, "slices": slices, "top": top, "bottom": bottom}, cfg)
    return {"ok": False, "error": f"ladder plan belum tersedia di {chain_id}"}


def _bnb_top(top) -> float:
    """Form and settings say "start this far below the price"; the BNB executor reads a signed percent from the price."""
    return -abs(float(top or 0)) or 0.0


def _unsent(message):
    """Only for local validation failures before calling a trade executor."""
    return dict(ok=False, sent=False, retryable=True, stage="prepare", error=message)


def execute_elysium(action: str, body: dict, wallet: str, cfg: dict, store, on_step=None) -> dict:
    """Dispatch any trade command on Elysium through its executors."""
    eng = ensure_elysium()
    if eng is None:
        return {"ok": True, "dryRun": True, "practice": True, "chain": "elysium", "action": action, "note": "offline practice"}
    _sync_practice_env()
    eng.use(cfg)
    from .adapters.elysium import node as e_node
    from .core import tight as e_tight

    if on_step:
        on_step(f"Cek wallet & key Elysium untuk {action}…")
    tw = e_node.trade_wallet()
    if not tw.get("ok"):
        load_env(reload=True)
        tw = e_node.trade_wallet(force=True)
    if not tw.get("ok"):
        return _unsent("Wallet trading belum siap. Cek konfigurasi wallet dan executor.")
    w = tw["address"]
    auto_ = bool(body.get("_auto"))
    if on_step:
        on_step(f"Menjalankan {action} di Elysium ({body.get('symbol') or body.get('pool') or w[:8]})…")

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
            return _unsent("harga quote belum kebaca, coba lagi sebentar")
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
            return _unsent("posisi tidak ketemu (refresh portfolio dulu)")
        claim = action == "claim"
        return eng.run_trade("close.mjs", ["--pool", pool, "--ids", ",".join(ids)] + (["--claim"] if claim else []),
                             w, 300, pool=pool, kind="claim" if claim else "close", auto_=auto_,
                             symbol=body.get("symbol"), title=f"{'Claim fee' if claim else 'Close'} {body.get('symbol') or ''}")

    if action == "closeswap":
        row = eng._find_row(w, str(body["id"]), force=True)
        if row is None:
            return _unsent("posisi tidak ketemu (refresh portfolio dulu)")
        return eng.do_exit(row, w, cfg, auto_=auto_)

    if action == "reenter":
        row = eng._find_row(w, str(body["id"]), force=True)
        if row is None:
            return _unsent("posisi tidak ketemu (refresh portfolio dulu)")
        res = eng.do_reentry(row, w, cfg, auto_=auto_)
        if res.get("newId") and not auto_:
            store.move(row["id"], res["newId"], {"lastFire": time.time()})
        return res

    if action == "flip":
        row = eng._find_row(w, str(body["id"]), force=True)
        if row is None:
            return _unsent("posisi tidak ketemu (refresh portfolio dulu)")
        to = str(body.get("to") or ("bid" if row.get("kind") == "ask" else "ask"))
        if row.get("hooked") or row.get("dynamicFee"):
            return _unsent("pool ber-hook / fee dinamis: flip tidak didukung")
        res = eng.do_flip(row, w, to, auto_=auto_)
        if res.get("newId") and not auto_:
            store.move(row["id"], res["newId"], {"lastFire": time.time(), "flipReady": None, "flipNotified": None})
        return res

    if action == "swap":
        tok = str(body.get("token") or "").strip().lower()
        t = eng._resolve_swap_token(w, eng.cleanup_list(w), tok)
        if not t:
            return _unsent("token ini nggak ada saldo di wallet")
        pct = max(1.0, min(100.0, float(body.get("pct") or 100)))
        slip = max(0.05, min(50.0, float(body.get("slippage") or cfg["trade"].get("slippagePct", 1))))
        args = ["--token", t["token"], "--to", "usdc", "--amount", body.get("_raw") or ("all" if pct >= 100 else f"{pct:g}%"),
                "--slippage", f"{slip:g}", "--maxloss", str(cfg["trade"]["maxLossPct"])]
        if body.get("_raw"):
            args += ["--cap-balance"]            # sold by hand in the meantime: never more than what is left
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

    return _unsent(f"aksi Elysium '{action}' tidak dikenal")


def _swap_pct(body: dict) -> float | None:
    """The share to sell, or None when it makes no sense. The RH and Solana executors sell everything unless they get an amount."""
    try:
        pct = 100.0 if body.get("pct") in (None, "") else float(body["pct"])
    except (TypeError, ValueError):
        return None
    return pct if 0 < pct <= 100 else None


def execute_rh(action: str, body: dict, wallet: str, cfg: dict, on_step=None) -> dict:
    """Dispatch any trade command on Robinhood Chain through its executors."""
    eng = ensure_rh()
    if eng is None:
        return {"ok": True, "dryRun": True, "practice": True, "chain": "rh", "action": action, "note": "offline practice"}
    _sync_practice_env()
    eng.use(cfg)
    from .adapters.rh import node as r_node

    if on_step:
        on_step(f"Cek wallet & key RH untuk {action}…")
    tw = r_node.trade_wallet()
    if not tw.get("ok"):
        load_env(reload=True)
        tw = r_node.trade_wallet(force=True)
    if not tw.get("ok"):
        return _unsent("Wallet trading belum siap. Cek konfigurasi wallet dan executor.")
    w = tw["address"]
    prac = practice_mode()
    extra = ["--dry-run", "--owner", w] if prac else []

    def _find_rh_row() -> dict | None:
        if on_step:
            on_step("Membaca posisi RH terbaru dari chain…")
        pf = normalize_rh_portfolio(eng.portfolio_of(w, force=True))
        gid = str(body.get("id") or "")
        pool = str(body.get("pool") or "").lower()
        for r in pf.get("rows") or []:
            if (r.get("id") == gid if gid else pool and str(r.get("pool") or "").lower() == pool):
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
        if on_step:
            on_step(f"Menjalankan open_ladder.mjs (${usd:,.0f})…")
        res = r_node.run("open_ladder.mjs", args + extra, timeout=600, on_step=on_step)
        res["practice"] = prac
        return res

    if action in ("close", "claim"):
        row = _find_rh_row() if not body.get("ids") else None
        ids = _ids_of(row)
        if not ids:
            return _unsent("posisi RH tidak ketemu (refresh portfolio dulu)")
        args = ["--ids", ",".join(ids)] + (["--claim"] if action == "claim" else [])
        if action == "claim" and not prac:
            try:                                         # prices for the record below, never a reason not to claim
                row = row or next((r for r in eng.portfolio_of(w).get("rows") or []
                                   if set(ids) & {str(p.get("tokenId")) for p in r.get("positions") or []}), None)
            except Exception:
                row = None
        if on_step:
            on_step(f"Menjalankan close.mjs ({len(ids)} NFT)…")
        res = r_node.run("close.mjs", args + extra, timeout=300, on_step=on_step)
        res["practice"] = prac
        if action == "claim" and res.get("ok") and not res.get("dryRun"):
            try:
                usd = _rh_claim_usd(row, res.get("received"), eng.STATE["ix"].eth_usd())
                record_rh_claim(ids, usd if usd is not None else float((row or {}).get("feesUsd") or body.get("feesUsd") or 0))
            except Exception as exc:                     # the claim is done: a failed note must not report it as unknown
                print(f"[rh] claim not recorded: {type(exc).__name__}", file=sys.stderr, flush=True)
        return res

    if action in ("closeswap", "reenter"):
        row = None if body.get("ids") and body.get("pool") else _find_rh_row()
        ids = _ids_of(row)
        if not ids:
            return _unsent("posisi RH tidak ketemu (refresh portfolio dulu)")
        pos = cfg["position"]
        args = ["--ids", ",".join(ids), "--maxloss", str(float(body.get("maxloss") or cfg["trade"]["maxLossPct"]))]
        if body.get("pool"):
            args += ["--pool", str(body["pool"])]
        if action == "reenter":
            if any(body.get(k) is not None for k in ("slices", "top", "bottom")):
                args += ["--reopen", "--slices", str(int(body.get("slices") or len(ids))),
                         "--top", str(float(body.get("top") if body.get("top") is not None else pos["rangeTopPct"])),
                         "--bottom", str(float(body.get("bottom") or pos["rangeBottomPct"]))]
            else:
                args += ["--reopen", "--same"]           # no range asked for: the one that was closed
        if on_step:
            on_step(f"Menjalankan reenter.mjs ({action}, {len(ids)} NFT)…")
        res = r_node.run("reenter.mjs", args + extra, timeout=900, on_step=on_step)
        res["practice"] = prac
        if action == "reenter" and res.get("ok") and not res.get("dryRun"):
            pool_id = str(body.get("pool") or (row or {}).get("pool") or "")
            res.setdefault("newId", str(body.get("id") or (f"rh-{pool_id[:10]}" if pool_id else "")))
        return res

    if action == "flip":
        row = _find_rh_row()
        ids = _ids_of(row)
        if not ids:
            return _unsent("posisi RH tidak ketemu (refresh portfolio dulu)")
        to = str(body.get("to") or ("bid" if (row or {}).get("kind") == "ask" else "ask"))
        args = ["--ids", ",".join(ids), "--flip", to]
        if body.get("pool"):
            args += ["--pool", str(body["pool"])]
        res = r_node.run("reenter.mjs", args + extra, timeout=900, on_step=on_step)
        res["practice"] = prac
        if res.get("ok") and not res.get("dryRun"):
            if res.get("positions"):
                dep_usd = (row or {}).get("valueUsd")
                kind = "ask" if to == "ask" else "ladder"
                record_rh_flip([str(x) for x in res["positions"]], kind, dep_usd)
            pool_id = str(body.get("pool") or (row or {}).get("pool") or "")
            res.setdefault("newId", str(body.get("id") or (f"rh-{pool_id[:10]}" if pool_id else "")))
        return res

    if action == "cleanup":
        lst = eng.cleanup_list(w)
        args = ["--tokens", json.dumps(lst), "--minusd", str(float(body.get("minusd") or 1)),
                "--maxloss", str(float(body.get("maxloss") or cfg["trade"]["maxLossPct"]))]
        if on_step:
            on_step(f"Menjalankan cleanup.mjs ({len(lst)} token)…")
        res = r_node.run("cleanup.mjs", args + extra, timeout=900, on_step=on_step)
        res["practice"] = prac
        return res

    if action == "swap":
        tok = str(body.get("token") or "").strip().lower()
        lst = eng.cleanup_list(w)
        t = next((x for x in lst if x["token"] == tok), None)
        if not t:
            return _unsent("token tidak ada di daftar wallet RH")
        amount = body.get("_raw") or "all"
        if not body.get("_raw"):
            pct = _swap_pct(body)
            if pct is None:
                return _unsent("Persentase swap harus 1 sampai 100")
            if pct < 100:
                from .adapters.base import share
                try:
                    chain = eng.chain
                    raw = chain.to_int(chain.words(chain.multicall([(tok, chain.SEL["balanceOf"] + chain.addr_word(w))])[0])[0])
                except Exception:
                    return _unsent("Saldo token belum bisa dibaca. Tidak ada yang dijual, coba lagi.")
                amount = str(share(raw, pct))
                if amount == "0":
                    return _unsent("Saldo token di wallet RH 0")
        args = ["--pool", t["pool"], "--amount", amount, "--maxloss", str(cfg["trade"]["maxLossPct"])]
        if on_step:
            on_step(f"Menjalankan swap.mjs ({t.get('symbol') or tok[:8]})…")
        res = r_node.run("swap.mjs", args + extra, timeout=300, on_step=on_step)
        res["practice"] = prac
        return res

    return _unsent(f"aksi RH '{action}' belum didukung")


_SOL_USD_CACHE: dict[str, float] = {}


def _last_sol_usd() -> float | None:
    return _SOL_USD_CACHE.get("v")


NO_SOL_PRICE = "Harga SOL belum kebaca, jadi jumlah SOL-nya nggak bisa dihitung."


def _sol_usd_now() -> float | None:
    """The price the pool list already read. Asked for only when nothing was read since the start, at most twice a minute."""
    got = _last_sol_usd()
    if got or _offline() or time.time() - _SOL_USD_CACHE.get("asked", 0) < 30:
        return got
    _SOL_USD_CACHE["asked"] = time.time()
    try:
        from .adapters.base import http_json
        mint = "So11111111111111111111111111111111111111112"
        pairs = http_json(f"https://api.dexscreener.com/tokens/v1/solana/{mint}", timeout=8)
        best = max((p for p in pairs if (p.get("baseToken") or {}).get("address") == mint and float(p.get("priceUsd") or 0) > 0),
                   key=lambda p: float((p.get("liquidity") or {}).get("usd") or 0))
        _SOL_USD_CACHE["v"] = float(best["priceUsd"])
    except Exception:
        return None
    return _last_sol_usd()


def _sync_solana_env() -> None:
    load_env(reload=True)
    if os.environ.get("SOLANA_PRIVATE_KEY") and not os.environ.get("DLMM_PRIVATE_KEY"):
        os.environ["DLMM_PRIVATE_KEY"] = os.environ["SOLANA_PRIVATE_KEY"]
    if os.environ.get("SOLANA_WALLET") and not os.environ.get("DLMM_WALLET"):
        os.environ["DLMM_WALLET"] = os.environ["SOLANA_WALLET"]
    if os.environ.get("HELIUS_API_KEY") and not os.environ.get("SOLANA_RPC_URL"):
        os.environ["SOLANA_RPC_URL"] = f"https://mainnet.helius-rpc.com/?api-key={os.environ['HELIUS_API_KEY'].strip()}"


def ensure_solana():
    """Return (adapters.solana.engine, dlmm_cfg) for real Meteora DLMM pools, PING, portfolio, and executors."""
    if _offline():
        return None, None
    _sync_solana_env()
    from .adapters.solana import HOME, engine as sol, settings as d_settings
    base_cfg = json.loads((HOME / "config.json").read_text())
    try:
        dlmm_cfg = d_settings.apply(base_cfg, d_settings.load())
    except Exception:
        dlmm_cfg = base_cfg
    return sol, dlmm_cfg


def _normalize_dlmm_row(r: dict) -> dict:
    """Convert a Meteora DLMM pool row into the unified LP-Terminal app.js row schema."""
    fees = r.get("fees") or {}
    fp = r.get("feePctDay") or {}
    pool = r.get("pool") or ""
    if r.get("solUsd"):
        _SOL_USD_CACHE["v"] = float(r["solUsd"])
    return {
        "chain": "solana",
        "pool": pool,
        "token": r.get("tokenMint") or "",
        "quote": "So11111111111111111111111111111111111111112",
        "symbol": r.get("symbol") or (r.get("name") or "").split("-")[0],
        "quoteSymbol": "SOL",
        "dex": f"DLMM {r.get('binStep') or 0}bp",
        "binStep": r.get("binStep"),
        "lpFeePct": r.get("baseFeePct"),
        "tvlUsd": r.get("tvlUsd"),
        "mcapUsd": r.get("mcapUsd"),
        "priceUsd": r.get("priceUsd"),
        "volMcap24h": r.get("volMcap24h"),
        "feePace24h": fp.get("24h"),
        "ageHours": r.get("poolAgeHours"),
        "vol": {"5m": 0, "1h": r.get("vol1h") or 0, "6h": 0, "24h": r.get("vol24") or 0},
        "fees": {"5m": 0, "1h": fees.get("1h") or 0, "6h": fees.get("4h") or 0, "24h": fees.get("24h") or 0},
        "feePctDay": {"5m": None, "1h": fp.get("1h"), "6h": fp.get("4h"), "24h": fp.get("24h")},
        "swaps": {"1h": None},
        "chg": {"5m": r.get("chg5m"), "1h": r.get("priceChg1h"), "6h": r.get("priceChg6h"), "24h": r.get("priceChg24h")},
        "txns": {},
        "verdict": {
            "level": str((r.get("verdict") or {}).get("level") or "WAIT"),
            "score": int((r.get("verdict") or {}).get("score") or 0),
            "reasons": list((r.get("verdict") or {}).get("reasons") or []),
            "info": list((r.get("verdict") or {}).get("info") or []),
            "gatesFailed": list((r.get("verdict") or {}).get("gatesFailed") or []),
            "flags": list((r.get("verdict") or {}).get("flags") or []),
        },
        "icon": r.get("icon"),
        "solUsd": r.get("solUsd"),
        "url": f"https://app.meteora.ag/dlmm/{pool}",
    }


def solana_pools(cfg: dict, force: bool = False) -> dict | None:
    """Fetch Meteora DLMM pools with DexScreener mcap/vol/age enrichment and working PING ranking."""
    sol, dlmm_cfg = ensure_solana()
    if sol is None:
        return None
    from .adapters.base import mark_clones, ping_payload, rank_ping
    from .core import filters as core_filters

    min_tvl = float((cfg.get("gates") or {}).get("minTvlUsd") or 2000)
    raw = sol.pool_rows(dlmm_cfg, min_tvl=min(min_tvl, 2000), force=force)
    rows = [_normalize_dlmm_row(r) for r in (raw.get("rows") or [])]
    if raw.get("solUsd"):
        _SOL_USD_CACHE["v"] = float(raw["solUsd"])
    mark_clones(rows)
    ping_rows = rank_ping(rows, cfg)
    rows.sort(key=lambda r: ((r.get("feePctDay") or {}).get("1h") or -1), reverse=True)
    sol_usd = raw.get("solUsd") or _last_sol_usd()
    return {
        "chain": "solana",
        "t": raw.get("t") or time.time(),
        "rows": rows[: int(cfg.get("scan", {}).get("maxPools") or 200)],
        "ping": ping_payload(ping_rows, cfg),
        "pingCfg": cfg["ping"],
        "sizeUsd": core_filters.planned_size_usd(cfg),
        "maxPositionUsd": core_filters.max_position_usd(cfg),
        "ethUsd": sol_usd,
        "solUsd": sol_usd,
        "index": {"pools": len(rows), "coverageHours": 24.0, "swaps": len(rows)},
    }


def solana_search(term: str, cached_rows: list[dict], cfg: dict) -> list[dict]:
    """Fast Solana search: instant in-memory filter + on-demand Meteora token_pools lookup for base58 mints."""
    t_low = term.lower()
    hit = [r for r in cached_rows if not t_low or t_low in f"{r.get('symbol')} {r.get('token')} {r.get('pool')}".lower()]
    if term and 32 <= len(term) <= 44 and " " not in term:
        sol, dlmm_cfg = ensure_solana()
        if sol is not None:
            try:
                tp = sol.token_pools(dlmm_cfg, term)
                seen = {r.get("pool") for r in hit}
                for r in (tp.get("rows") or []):
                    nr = _normalize_dlmm_row(r)
                    if nr["pool"] not in seen:
                        hit.append(nr)
                        seen.add(nr["pool"])
            except Exception:
                pass
    return hit[:50]


def _solana_flips_path() -> Path:
    return DATA / "solana" / "flips.json"


def _load_solana_flips() -> dict:
    p = _solana_flips_path()
    try:
        if p.exists():
            data = json.loads(p.read_text())
            if isinstance(data, dict):
                return data
    except Exception:
        pass
    return {}


def record_solana_flip(positions: list[str], kind: str, deposit_usd: float | None = None) -> None:
    if not positions:
        return
    flips = _load_solana_flips()
    entry = {"kind": kind, "depositUsd": deposit_usd, "ts": int(time.time())}
    for pid in positions:
        flips[str(pid)] = entry
    p = _solana_flips_path()
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(json.dumps(flips, indent=2))


def solana_portfolio(wallet: str, cfg: dict, balances_fn=None) -> dict | None:
    """Real on-chain Meteora DLMM portfolio, normalized to unified app.js USD schema."""
    sol, dlmm_cfg = ensure_solana()
    if sol is None or not wallet:
        return None
    pf = sol.portfolio(wallet, dlmm_cfg)
    sol_usd = _sol_usd_now() or 150.0
    bal_extra = balances_fn(wallet) if callable(balances_fn) else {}
    wallet_sol = pf.get("walletSol") if pf.get("walletSol") is not None else bal_extra.get("native")
    wallet_usdc = bal_extra.get("quote")
    sol_flips = _load_solana_flips()

    # Group positions by pool so multi-slice ladders show as clean rows matching Elysium/RH
    by_pool: dict[str, dict] = {}
    for r in (pf.get("rows") or []):
        pid = r.get("pool") or ""
        g = by_pool.get(pid)
        pos_id = str(r.get("position") or "")
        in_rng = bool(r.get("inRange"))
        is_below = bool(r.get("below"))
        r_min = float(r["rangeMin"]) if r.get("rangeMin") not in (None, "") else None
        r_max = float(r["rangeMax"]) if r.get("rangeMax") not in (None, "") else None
        px = float(r["price"]) if r.get("price") not in (None, "") else None
        if g is None:
            val_sol = float(r.get("poolBalancesSol") or 0)
            fee_sol = float(r.get("poolUnclaimedSol") or 0)
            pnl_sol = float(r.get("poolPnlSol") if r.get("poolPnlSol") is not None else (r.get("pnlSol") or 0))
            dep_sol = float(r.get("poolDepositSol") or 0)
            raw_pnl_pct = r.get("poolPnlPct") if r.get("poolPnlPct") is not None else r.get("pnlPct")
            try:
                pnl_pct = round(float(raw_pnl_pct), 2) if raw_pnl_pct not in (None, "") else (round(pnl_sol / dep_sol * 100.0, 2) if dep_sol > 0 else 0.0)
            except Exception:
                pnl_pct = 0.0
            mcap = float(r["mcapUsd"]) if r.get("mcapUsd") not in (None, "") else None
            bstep = r.get("binStep")
            fee_pct = r.get("baseFeePct") if r.get("baseFeePct") is not None else r.get("lpFeePct")
            g = {
                "id": f"sol-{pid[:10]}",
                "pool": pid,
                "symbol": r.get("symbol") or pid[:6],
                "quoteSymbol": "SOL",
                "dex": f"DLMM {bstep}bp" if bstep else "DLMM",
                "binStep": bstep,
                "lpFeePct": round(float(fee_pct), 2) if fee_pct not in (None, "") else None,
                "positions": [{"tokenId": pos_id or pid[:8]}],
                "posCount": 1,
                "inRangeCount": 1 if in_rng else 0,
                "_belowCount": 1 if is_below else 0,
                "ofPool": 1,
                "nth": 1,
                "valueUsd": round(val_sol * sol_usd, 2),
                "feesUsd": round(fee_sol * sol_usd, 2),
                "pnlUsd": round(pnl_sol * sol_usd, 2),
                "depositUsd": round(dep_sol * sol_usd, 2),
                "pnlPct": pnl_pct,
                "heldHours": round(float(r["heldMin"]) / 60, 2) if r.get("heldMin") not in (None, "") else None,
                "rangeMin": r_min,
                "rangeMax": r_max,
                "price": px,
                "mcapUsd": mcap,
                "events": r.get("events") or [],
            }
            by_pool[pid] = g
        else:
            if pos_id:
                g["positions"].append({"tokenId": pos_id})
                g["posCount"] = len(g["positions"])
            if in_rng:
                g["inRangeCount"] = int(g.get("inRangeCount") or 0) + 1
            if is_below:
                g["_belowCount"] = int(g.get("_belowCount") or 0) + 1
            if r_min is not None:
                g["rangeMin"] = r_min if g["rangeMin"] is None else min(g["rangeMin"], r_min)
            if r_max is not None:
                g["rangeMax"] = r_max if g["rangeMax"] is None else max(g["rangeMax"], r_max)
            if px is not None and g.get("price") is None:
                g["price"] = px

    rows = []
    for g in by_pool.values():
        below_all = int(g.pop("_belowCount", 0)) >= int(g.get("posCount") or 1)
        g["state"] = "in" if int(g.get("inRangeCount") or 0) > 0 else ("below" if below_all else "above")
        pos_ids = [str(x.get("tokenId") or "") for x in (g.get("positions") or [])]
        fmeta = next((sol_flips[pid] for pid in pos_ids if pid in sol_flips), None)
        g["kind"] = str(fmeta.get("kind") or "bid") if isinstance(fmeta, dict) else "bid"
        r_min, r_max, px = g.get("rangeMin"), g.get("rangeMax"), g.get("price")
        g["rangePct"] = round(((px - r_min) / (r_max - r_min)) * 100.0, 2) if (px is not None and r_min is not None and r_max is not None and r_max > r_min) else None
        g["widthPct"] = round(((r_max - r_min) / r_min) * 100.0, 2) if (r_min and r_max and r_min > 0) else None
        g["edgePct"] = round(min(abs(px - r_min) / px, abs(r_max - px) / px) * 100.0, 2) if (g["state"] == "in" and px and r_min is not None and r_max is not None and px > 0) else None
        g["abovePct"] = round(((px - r_max) / r_max) * 100.0, 2) if (g["state"] == "above" and px and r_max and r_max > 0) else None
        mcap = g.get("mcapUsd")
        g["capLo"] = round(mcap * (r_min / px), 2) if (mcap and px and r_min and px > 0) else None
        g["capHi"] = round(mcap * (r_max / px), 2) if (mcap and px and r_max and px > 0) else None
        rows.append(g)
    val_usd = round(float(pf.get("valueSol") or 0) * sol_usd, 2)
    fee_usd = round(float(pf.get("unclaimedSol") or 0) * sol_usd, 2)
    pnl_usd = round(float(pf.get("pnlSol") or 0) * sol_usd, 2)
    dep_usd = round(float(pf.get("depositSol") or 0) * sol_usd, 2)
    wallet_usd = round(float(wallet_sol or 0) * sol_usd + float(wallet_usdc or 0), 2) if (wallet_sol is not None or wallet_usdc is not None) else None
    return {
        "chain": "solana",
        "t": pf.get("t") or time.time(),
        "wallet": wallet,
        "rows": rows,
        "valueUsd": val_usd,
        "netUsd": val_usd,
        "feesUsd": fee_usd,
        "pnlUsd": pnl_usd,
        "depositUsd": dep_usd,
        "walletUsd": wallet_usd,
        "balances": {
            "usdc": wallet_usdc,
            "hype": wallet_sol,
            "whype": 0,
            "quote": wallet_usdc,
            "native": wallet_sol,
            "quoteSymbol": "USDC",
            "nativeSymbol": "SOL",
        },
        "partial": False,
        "solUsd": sol_usd,
        "ethUsd": sol_usd,
    }


def _nothing_signed_yet() -> bool:
    """True only when the operation's own trace proves that no transaction was handed to an RPC,
    and the pre-sign gate has not closed. Without a trace there is no proof."""
    from .core.execution import child_env
    trace = child_env({}).get("LP_EXEC_TRACE")
    try:
        return bool(trace) and Path(trace).stat().st_size == 0 and not any(
            Path(trace + mark).exists() for mark in (".expired", ".tripped"))
    except OSError:
        return False


def reenter_again(res: dict) -> bool:
    """A clicked re-entry that ran out of time or price before anything was signed may start over, once, behind a new
    gate: the click asked for the price of now. Clears the mark of the old gate. An RPC that is refusing stays refused."""
    from .core.execution import child_env
    trace = child_env({}).get("LP_EXEC_TRACE")
    if not (trace and res.get("ok") is False and res.get("sent") is False and res.get("retryable") is True
            and not res.get("requiresAttention") and not res.get("signatures")
            and res.get("status") in ("expired", "price_moved", "rpc_unavailable")):
        return False
    mark = Path(trace + ".expired")
    try:
        if Path(trace).stat().st_size or Path(trace + ".tripped").exists() or (mark.exists() and mark.read_text() == "circuit"):
            return False
        mark.unlink(missing_ok=True)
        return True
    except OSError:
        return False


def _run_reenter(d_node, args: list[str], auto_: bool, on_step=None) -> dict:
    """reenter.mjs (close + swap, or re-entry), tried again when an RPC hiccup stopped it before sending.

    An RPC node that lags a slot does not know the newest blockhash yet and answers "expired" within
    seconds. The next try reads positions, price and quote again, so nothing old is reused.
    """
    for wait in (1.5, 3.0, None):
        res = d_node.run("reenter.mjs", args, timeout=1500, on_step=on_step)
        if not (res.get("ok") is False and res.get("sent") is False and res.get("retryable") is True
                and not res.get("requiresAttention") and not res.get("signatures")
                and res.get("status") in ("expired", "rpc_unavailable") and _nothing_signed_yet()):
            return res
        if wait is not None:
            if on_step:
                on_step("RPC belum sinkron, belum ada yang dikirim. Dicoba lagi…")
            time.sleep(wait)
    # For a rule this is "not ready": it looks again at the next check instead of counting a failure.
    return {**res, "reason": "rpc_unsynced", **({"notReady": True} if auto_ else {}),
            "error": "RPC belum sinkron, sudah dicoba 3x. Belum dikirim."}


def execute_solana(action: str, body: dict, wallet: str, cfg: dict, on_step=None) -> dict:
    """Dispatch Solana DLMM trade commands through the real Meteora SDK executors."""
    sol, dlmm_cfg = ensure_solana()
    if sol is None:
        return {"ok": True, "dryRun": True, "practice": True, "chain": "solana", "action": action, "note": "offline practice"}
    if practice_mode():
        if on_step:
            on_step(f"[practice] simulasi {action} di Solana DLMM lolos")
        return {"ok": True, "dryRun": True, "practice": True, "chain": "solana", "action": action,
                "note": f"Simulasi {action} di Solana DLMM lolos (LP_PRACTICE_MODE=true)"}
    from .adapters.solana import node as d_node
    if on_step:
        on_step(f"Cek wallet & key Solana untuk {action}…")
    _sync_solana_env()
    tw = d_node.trade_wallet()
    if not tw.get("ok"):
        _sync_solana_env()
        tw = d_node.trade_wallet(force=True)
    if not tw.get("ok"):
        if not d_node.key_configured():
            return {"ok": False, "error": "Wallet Solana belum dikonfigurasi", "sent": False, "retryable": True}
        return {"ok": False, "error": "Wallet Solana tidak dapat dibaca", "sent": False, "retryable": True}
    w = tw["pubkey"]

    def _resolve_positions() -> tuple[str, list[str]]:
        pool = str(body.get("pool") or "")
        pos_ids = [str(x) for x in (body.get("positions") or body.get("ids") or []) if x]
        if (not pool or not pos_ids) and (body.get("id") or pool):
            if on_step:
                on_step("Membaca posisi Solana terbaru dari chain…")
            pf = solana_portfolio(w, cfg) or {}
            gid = str(body.get("id") or "")
            for r in pf.get("rows") or []:
                if (r.get("id") == gid if gid else pool and r.get("pool") == pool):
                    pool = pool or r["pool"]
                    pos_ids = pos_ids or [str(p["tokenId"]) for p in r.get("positions") or [] if p.get("tokenId")]
                    break
        return pool, pos_ids

    if action == "open":
        pos = cfg["position"]
        sol_usd = None if body.get("sol") else _sol_usd_now()
        if not body.get("sol") and not sol_usd:
            return _unsent(NO_SOL_PRICE)
        sol_amt = float(body.get("sol") or (float(body["usd"]) / sol_usd))
        slices = int(body.get("slices") or pos["ladderSlices"])
        args = d_node.ladder_args(
            str(body["pool"]), sol_amt, slices,
            abs(float(body.get("bottom") or pos["rangeBottomPct"])),
            float(body["top"] if body.get("top") not in (None, "") else pos["rangeTopPct"]),
            str(body.get("strategy") or "spot"),
        )
        if on_step:
            on_step(f"Menjalankan open_ladder.mjs ({sol_amt:.2f} SOL · {slices} slice)…")
        return d_node.run("open_ladder.mjs", args, timeout=900, on_step=on_step)

    if action == "claim":
        pool, pos_ids = _resolve_positions()
        if not pool or not pos_ids:
            return {"ok": False, "error": "Posisi Solana tidak ditemukan. Refresh portfolio.",
                    "sent": False, "retryable": True, "stage": "prepare"}
        from .core.execution import batch
        # Each position has its own fee balance. Process every distinct ID,
        # including out-of-range positions that may still have accrued fees.
        pos_ids = list(dict.fromkeys(pos_ids))
        numbers = {pid: i for i, pid in enumerate(pos_ids, 1)}

        def claim_slice(pid):
            label = f"Slice {numbers[pid]}/{len(pos_ids)}"
            if on_step:
                on_step(f"{label} · cek fee dan siapkan claim…")
            item = d_node.run("claim_fee.mjs", ["--pool", pool, "--position", pid], timeout=300)
            if item.get("ok") and not item.get("noop") and not item.get("signatures"):
                from .core.execution import unknown
                return unknown("claim")
            if on_step and item.get("ok"):
                on_step(f"{label} · " + ("tanpa fee, dilewati" if item.get("noop") else "claim terkonfirmasi"))
            return item

        result = batch(pos_ids, claim_slice)
        if result.get("ok"):
            skipped = sum(r.get("noop") is True for r in result["results"])
            claimed = len(pos_ids) - skipped
            result["note"] = (f"Fee diklaim dari {claimed}/{len(pos_ids)} slice."
                              if claimed else "Belum ada fee yang bisa diklaim. Tidak ada transaksi dikirim.")
            if claimed and skipped:
                result["note"] += f" {skipped} slice tanpa fee dilewati."
        return result

    if action == "close":
        pool, pos_ids = _resolve_positions()
        if not pool or not pos_ids:
            return _unsent("Missing Solana position")
        from .core.execution import batch
        return batch(pos_ids, lambda pid: d_node.run("close_position.mjs",
                     ["--pool", pool, "--position", pid], timeout=300, on_step=on_step))

    if action in ("closeswap", "reenter"):
        pool, pos_ids = _resolve_positions()
        if not pool or not pos_ids:
            return {"ok": False, "error": "Posisi Solana tidak ditemukan. Refresh portfolio.",
                    "sent": False, "retryable": True, "stage": "prepare"}
        pos = cfg["position"]
        args = ["--pool", pool, "--positions", ",".join(pos_ids),
                "--maxloss", str(float(body.get("maxloss") or cfg["trade"]["maxLossPct"]))]
        if action == "reenter":
            args += ["--reopen", "--strategy", str(body.get("strategy") or pos.get("strategy") or "spot")]
            if body.get("bottom") is not None:
                args += [
                    "--slices", str(int(body.get("slices") or len(pos_ids) or pos["ladderSlices"])),
                    "--bottom", str(abs(float(body["bottom"]))),
                    "--top", str(float(body.get("top") or 0)),
                ]
            else:
                args += ["--match-old"]
                if body.get("slices"):
                    args += ["--slices", str(int(body["slices"]))]
                if body.get("top") is not None:
                    args += ["--top", str(float(body["top"]))]
        if on_step:
            on_step(f"Menjalankan reenter.mjs ({action} · {len(pos_ids)} posisi)…")
        res = _run_reenter(d_node, args, bool(body.get("_auto")), on_step)
        if action == "reenter" and res.get("ok") and not res.get("dryRun"):
            res.setdefault("newId", str(body.get("id") or f"sol-{pool[:10]}"))
        return res

    if action == "flip":
        pool, pos_ids = _resolve_positions()
        if not pool or not pos_ids:
            return {"ok": False, "error": "Posisi Solana tidak ditemukan. Refresh portfolio.",
                    "sent": False, "retryable": True, "stage": "prepare"}
        to = str(body.get("to") or "ask").lower()
        if to not in ("ask", "bid"):
            to = "ask"
        if on_step:
            on_step(f"Menjalankan flip_bidask.mjs (→ {to} · {len(pos_ids)} posisi)…")
        res = d_node.run("flip_bidask.mjs", ["--pool", pool, "--positions", ",".join(pos_ids), "--to", to], timeout=900, on_step=on_step)
        if res.get("ok") and not res.get("dryRun"):
            new_positions = [str(x) for x in (res.get("positions") or []) if x]
            if new_positions:
                dep_usd = None
                try:
                    raw_dep = body.get("depositUsd")
                    dep_usd = float(raw_dep) if raw_dep is not None else None
                except Exception:
                    dep_usd = None
                record_solana_flip(new_positions, "ask" if to == "ask" else "bid", dep_usd)
            res.setdefault("newId", str(body.get("id") or f"sol-{pool[:10]}"))
        return res

    if action == "swap":
        mint = str(body.get("mint") or body.get("token") or "").strip()
        if not mint:
            return _unsent("mint token Solana kosong")
        args = ["--mint", mint, "--maxloss", str(float(body.get("maxloss") or cfg["trade"]["maxLossPct"]))]
        if body.get("pool"):
            args += ["--pool", str(body["pool"])]
        if not body.get("_raw"):
            pct = _swap_pct(body)
            if pct is None:
                return _unsent("Persentase swap harus 1 sampai 100")
            if pct < 100:
                from .adapters.base import share
                from .adapters.solana.adapter import held
                try:
                    amount = share(held(w, mint)[0], pct)
                except Exception:
                    return _unsent("Saldo token belum bisa dibaca. Tidak ada yang dijual, coba lagi.")
                if amount <= 0:
                    return _unsent("Saldo token di wallet Solana 0")
                args += ["--amount", str(amount)]
        if on_step:
            on_step(f"Menjalankan sell.mjs ({mint[:8]}…)…")
        if body.get("_raw"):
            args += ["--amount", body["_raw"]]
        return d_node.run("sell.mjs", args, timeout=300, on_step=on_step)

    if action == "cleanup":
        if on_step:
            on_step("Menjalankan cleanup.mjs (jual sisa token → SOL)…")
        res = d_node.run("cleanup.mjs", ["--maxloss", str(float(body.get("maxloss") or cfg["trade"]["maxLossPct"]))], timeout=600, on_step=on_step)
        return _normalize_cleanup_result(res)

    return _unsent(f"aksi Solana '{action}' belum didukung")


def _normalize_cleanup_result(res: dict) -> dict:
    """Ensure cleanup token entries always expose a string `token` field (Solana cleanup.mjs emits `mint`)."""
    if not isinstance(res, dict):
        return {"ok": False, "error": "invalid cleanup response"}
    raw_tokens = res.get("tokens")
    if isinstance(raw_tokens, list):
        norm = []
        for t in raw_tokens:
            if not isinstance(t, dict):
                continue
            item = dict(t)
            tok = str(item.get("token") or item.get("mint") or "").strip()
            item["token"] = tok
            if tok and not item.get("mint"):
                item["mint"] = tok
            norm.append(item)
        res = {**res, "tokens": norm}
    return res


def swap_tokens_for(chain_id: str, wallet: str) -> list[dict] | None:
    """List swappable wallet tokens using each pillar's native engine."""
    if _offline() or not wallet:
        return None
    if chain_id == "elysium":
        eng = ensure_elysium()
        return eng.cleanup_list(wallet) if eng is not None else None
    if chain_id == "rh":
        eng = ensure_rh()
        return eng.cleanup_list(wallet) if eng is not None else None
    if chain_id == "solana":
        sol, _ = ensure_solana()
        if sol is None:
            return None
        try:
            res = sol.leftovers(wallet)
            out = []
            for t in (res.get("rows") or []):
                out.append({
                    "chain": "solana",
                    "token": t.get("mint") or "",
                    "symbol": t.get("symbol") or (t.get("mint") or "")[:6],
                    "balance": float(t.get("ui") or 0),
                    "valueUsd": float(t.get("valueUsd") or 0),
                    "pool": t.get("pool"),
                })
            return out
        except Exception:
            return None
    return None


def swap_quote_for(chain_id: str, wallet: str, token: str, pct: float, slippage: float) -> dict | None:
    """Get swap quote via Elysium's real KyberSwap + Uniswap pool comparator."""
    if _offline() or not wallet:
        return None
    if chain_id == "elysium":
        eng = ensure_elysium()
        if eng is None:
            return None
        lst = eng.cleanup_list(wallet)
        tok = str(token or "").strip().lower()
        extra = eng._resolve_swap_token(wallet, lst, tok)
        if extra and not any(x["token"] == extra["token"] for x in lst):
            lst = lst + [extra]
        return eng.swap_quote(lst, tok, pct, slippage, to_usdc=True)
    return None


def tight_plan_for(chain_id: str, body: dict) -> dict | None:
    """Compute real tight-range open plan from the live pool snapshot on Elysium."""
    if _offline() or chain_id != "elysium":
        return None
    eng = ensure_elysium()
    if eng is None:
        return None
    from .adapters.elysium import chain as e_chain
    from .core import tight as e_tight
    pool = str(body.get("pool") or "").lower()
    row = eng._snapshot_row(pool)
    if not row or row.get("tick") is None:
        return {"ok": False, "error": "pool ini belum ada di snapshot (buka tab Pool dulu), atau tick-nya kosong"}
    key = row.get("key") or {}
    fee, tvl = (row.get("fees") or {}).get("1h"), row.get("tvlUsd")
    gross = (fee / tvl * 100) if fee is not None and tvl else None
    rev = e_tight.review_open(
        tick=int(row["tick"]), spacing=int(row.get("tickSpacing") or 0),
        width_pct=float(body.get("widthPct") or 1), usd=float(body.get("usd") or 0),
        quote_is_token0=key.get("currency0") == row.get("quote"),
        fee_ppm=row.get("lpFee"), slippage_bps=int(body.get("slippageBps") or 100),
        gross_pct_per_hour=gross,
    )
    rev.update(pool=pool, symbol=row.get("symbol"), quoteSymbol=row.get("quoteSymbol"),
               quoteUsd=row.get("quoteUsd"), tvlUsd=row.get("tvlUsd"))
    hooks = str(row.get("hooks") or e_chain.ZERO).lower()
    if rev.get("ok") and not ((row.get("dex") in ("v3", "v4")) and hooks == e_chain.ZERO and not row.get("dynamicFee")):
        rev.update(ok=False, unsupported=True, error="pool ber-hook atau fee dinamis: tight range tidak didukung")
    return rev


_BNB_EXEC_DIR = Path(__file__).resolve().parent / "executors" / "evm"


def _run_bnb_node(args: list[str], timeout: int = 300, on_step=None) -> dict:
    from .adapters.base import run_node
    load_env(reload=True)
    script = _BNB_EXEC_DIR / "bnb_v3.mjs"
    if not (_BNB_EXEC_DIR / "node_modules" / "ethers").exists():
        return _unsent("Dependensi ethers belum terpasang.")
    return run_node(["node", str(script), *args], _BNB_EXEC_DIR, timeout=timeout, on_step=on_step)


def _bnb_v4_cache_path() -> Path:
    return DATA / "bnb" / "v4_positions.json"


def _load_bnb_v4_ids(wallet: str) -> list[str]:
    p = _bnb_v4_cache_path()
    if not p.exists() or not wallet:
        return []
    try:
        raw = json.loads(p.read_text(encoding="utf-8"))
        ids = raw.get(wallet.lower()) or []
        return [str(x) for x in ids if str(x).isdigit()]
    except Exception:
        return []


def _save_bnb_v4_ids(wallet: str, ids: list[str], replace: bool = False) -> None:
    if not wallet:
        return
    p = _bnb_v4_cache_path()
    p.parent.mkdir(parents=True, exist_ok=True)
    try:
        raw = json.loads(p.read_text(encoding="utf-8")) if p.exists() else {}
    except Exception:
        raw = {}
    w = wallet.lower()
    clean = [str(x) for x in ids if str(x).isdigit()]
    if replace:
        merged = sorted(set(clean), key=int)
    else:
        existing = [str(x) for x in (raw.get(w) or []) if str(x).isdigit()]
        merged = sorted(set(existing + clean), key=int)
    raw[w] = merged
    try:
        p.write_text(json.dumps(raw, indent=2), encoding="utf-8")
    except Exception:
        pass


def _bnb_meta_path() -> Path:
    return DATA / "bnb" / "positions_meta.json"


def _load_bnb_meta() -> dict:
    p = _bnb_meta_path()
    if not p.exists():
        return {}
    try:
        return json.loads(p.read_text(encoding="utf-8"))
    except Exception:
        return {}


def _save_bnb_meta(meta: dict) -> None:
    p = _bnb_meta_path()
    p.parent.mkdir(parents=True, exist_ok=True)
    try:
        p.write_text(json.dumps(meta, indent=2), encoding="utf-8")
    except Exception:
        pass


def _record_bnb_open(ids: list[str], total_deposit_usd: float | None, kind: str | None = None) -> None:
    clean = [str(x) for x in (ids or []) if str(x).isdigit()]
    if not clean:
        return
    meta = _load_bnb_meta()
    now = time.time()
    n = len(clean)
    per = (float(total_deposit_usd) / n) if (total_deposit_usd and total_deposit_usd > 0) else None
    for tid in clean:
        entry = meta.get(tid) or {}
        entry.setdefault("openedAt", now)
        if per is not None:
            entry["depositUsd"] = round(per, 4)
        if kind:
            entry["kind"] = kind
        meta[tid] = entry
    _save_bnb_meta(meta)


def _record_bnb_claim(ids: list[str], claimed_usd: float | None) -> None:
    clean = [str(x) for x in (ids or []) if str(x).isdigit()]
    if not clean or not claimed_usd or float(claimed_usd) <= 0:
        return
    meta = _load_bnb_meta()
    now = time.time()
    per = float(claimed_usd) / len(clean)
    for tid in clean:
        entry = meta.get(tid) or {"openedAt": now}
        entry["claimedUsd"] = round(float(entry.get("claimedUsd") or 0.0) + per, 4)
        meta[tid] = entry
    _save_bnb_meta(meta)


_BNB_FEES: dict[str, float] = {}                 # unclaimed fee per NFT at the last read


def _last_bnb_fees(ids: list[str]) -> float | None:
    return sum(_BNB_FEES[i] for i in ids) if ids and all(i in _BNB_FEES for i in ids) else None


def _enrich_bnb_portfolio(res: dict) -> dict:
    rows = res.get("rows") or []
    if not rows:
        return res
    meta = _load_bnb_meta()
    now = time.time()
    dirty = False
    tot_val = 0.0
    tot_fees = 0.0
    tot_dep = 0.0
    tot_pnl = 0.0
    for r in rows:
        pos_list = r.get("positions") or []
        dep_sum = 0.0
        claimed_sum = 0.0
        earliest = None
        kind_override = None
        for p in pos_list:
            tid = str(p.get("tokenId") or "")
            if not tid:
                continue
            _BNB_FEES[tid] = float(p.get("feesUsd") or 0.0)
            m = meta.get(tid)
            if m is None:
                m = {"openedAt": now, "depositUsd": float(p.get("valueUsd") or 0.0), "kind": r.get("kind")}
                meta[tid] = m
                dirty = True
            dep_sum += float(m.get("depositUsd") or p.get("valueUsd") or 0.0)
            claimed_sum += float(m.get("claimedUsd") or 0.0)
            oa = float(m.get("openedAt") or now)
            earliest = oa if earliest is None else min(earliest, oa)
            if m.get("kind") == "ask":
                kind_override = "ask"
        val = float(r.get("valueUsd") or 0.0)
        fees = float(r.get("feesUsd") or 0.0)
        claimed = round(claimed_sum, 2)
        dep = round(dep_sum, 2) if dep_sum > 0 else val
        pnl = round(val + fees + claimed - dep, 2)
        pnl_pct = round((pnl / dep) * 100.0, 2) if dep > 0 else 0.0
        r["depositUsd"] = dep
        r["claimedUsd"] = claimed
        r["pnlUsd"] = pnl
        r["pnlPct"] = pnl_pct
        r["heldHours"] = round(max(0.0, (now - (earliest or now)) / 3600.0), 2)
        if kind_override:
            r["kind"] = kind_override
        tot_val += val
        tot_fees += fees
        tot_dep += dep
        tot_pnl += pnl
    if dirty:
        _save_bnb_meta(meta)
    res["valueUsd"] = round(tot_val, 2)
    res["netUsd"] = round(tot_val, 2)
    res["feesUsd"] = round(tot_fees, 2)
    res["depositUsd"] = round(tot_dep, 2)
    res["pnlUsd"] = round(tot_pnl, 2)
    return res


def bnb_portfolio(wallet: str, cfg: dict) -> dict | None:
    """Real on-chain PancakeSwap V3, Uniswap V3 & Uniswap V4 portfolio on BNB Smart Chain (56)."""
    if _offline() or not wallet:
        return None
    known = _load_bnb_v4_ids(wallet)
    args = ["--action", "portfolio", "--owner", wallet]
    if known:
        args += ["--v4-ids", ",".join(known)]
    res = _run_bnb_node(args, timeout=90)
    if not res.get("ok"):
        # Not "no positions": an empty answer here would switch every stop loss off.
        raise RuntimeError(f"Posisi BNB gagal dibaca. {res.get('error') or ''}".strip())
    if isinstance(res.get("v4TokenIds"), list):
        _save_bnb_v4_ids(wallet, res["v4TokenIds"], replace=not res.get("partial"))
    _enrich_bnb_portfolio(res)
    bnb_px = float(res.get("bnbUsd") or 0)
    if bnb_px > 0:
        res.setdefault("ethUsd", bnb_px)
    bal = res.get("balances") or {}
    if res.get("walletUsd") is None and bal:
        res["walletUsd"] = round(float(bal.get("usdc") or 0) + (float(bal.get("hype") or 0) + float(bal.get("whype") or 0)) * (bnb_px or 600.0), 2)
    res.setdefault("t", time.time())
    return res


_BSC_USDT = "0x55d398326f99059ff775485246999027b3197955"
_BSC_V3_DEXES = {"pancakeswap-v3-bsc": "pcs-v3", "uniswap-bsc": "uni-v3", "uniswap-v4-bsc": "uni-v4"}


def _parse_gt_bsc_pool(item: dict, now: float) -> dict | None:
    """Parse a GeckoTerminal BSC pool object into a unified LP-Terminal row (PancakeSwap V3 / Uniswap V3 USDT only)."""
    rel = item.get("relationships") or {}
    dex_id = ((rel.get("dex") or {}).get("data") or {}).get("id") or ""
    if dex_id not in _BSC_V3_DEXES:
        return None
    base_id = (((rel.get("base_token") or {}).get("data") or {}).get("id") or "").lower().replace("bsc_", "")
    quote_id = (((rel.get("quote_token") or {}).get("data") or {}).get("id") or "").lower().replace("bsc_", "")
    if _BSC_USDT not in (base_id, quote_id):
        return None
    a = item.get("attributes") or {}
    addr = (a.get("address") or "").lower()
    if not addr:
        return None
    name = str(a.get("name") or "")
    # e.g. "TOKEN / USDT 0.25%" or "USDT / TOKEN 1%"
    import re
    fee_m = re.search(r"(\d+(?:\.\d+)?)%", name)
    lp_fee_pct = float(fee_m.group(1)) if fee_m else 0.25
    clean_name = re.sub(r"\s+\d+(?:\.\d+)?%$", "", name).strip()
    parts = [x.strip() for x in clean_name.split("/")]
    sym_b, sym_q = (parts[0], parts[1]) if len(parts) >= 2 else (clean_name or "?", "USDT")
    if base_id == _BSC_USDT:
        token_addr, sym = quote_id, sym_q
        price_usd = float(a.get("quote_token_price_usd") or 0) or None
    else:
        token_addr, sym = base_id, sym_b
        price_usd = float(a.get("base_token_price_usd") or 0) or None
    if sym.upper() in ("USDT", "USDC", "BUSD", "FDUSD", "USD1"):
        return None

    tvl = float(a.get("reserve_in_usd") or 0) or None
    vol_raw = a.get("volume_usd") or {}
    v5, v1, v6, v24 = (float(vol_raw.get(k) or 0) for k in ("m5", "h1", "h6", "h24"))
    f5, f1, f6, f24 = (v * lp_fee_pct / 100.0 for v in (v5, v1, v6, v24))
    fee_pct_day = {
        "5m": (f5 / tvl * 100 * 288) if tvl else None,
        "1h": (f1 / tvl * 100 * 24) if tvl else None,
        "6h": (f6 / tvl * 100 * 4) if tvl else None,
        "24h": (f24 / tvl * 100) if tvl else None,
    }
    chg_raw = a.get("price_change_percentage") or {}
    chg = {k: (float(chg_raw[k2]) if chg_raw.get(k2) not in (None, "") else None)
           for k, k2 in (("5m", "m5"), ("1h", "h1"), ("6h", "h6"), ("24h", "h24"))}
    tx_raw = a.get("transactions") or {}
    t1 = tx_raw.get("h1") or {}
    t24 = tx_raw.get("h24") or {}
    swaps_1h = int(t1.get("buys") or 0) + int(t1.get("sells") or 0)
    mcap = float(a.get("market_cap_usd") or a.get("fdv_usd") or 0) or None
    age_h = None
    created = a.get("pool_created_at")
    if created:
        try:
            from datetime import datetime
            ts = datetime.fromisoformat(created.replace("Z", "+00:00")).timestamp()
            age_h = max(0.0, (now - ts) / 3600.0)
        except Exception:
            pass
    dex_tag = _BSC_V3_DEXES.get(dex_id, "v3")
    return {
        "chain": "bnb",
        "pool": addr,
        "token": token_addr,
        "quote": _BSC_USDT,
        "symbol": sym,
        "quoteSymbol": "USDT",
        "dex": dex_tag,
        "lpFeePct": lp_fee_pct,
        "tvlUsd": tvl,
        "mcapUsd": mcap,
        "volMcap24h": (v24 / mcap) if (v24 and mcap) else None,
        "feePace24h": fee_pct_day["24h"],
        "priceUsd": price_usd,
        "vol": {"5m": v5, "1h": v1, "6h": v6, "24h": v24},
        "fees": {"5m": f5, "1h": f1, "6h": f6, "24h": f24},
        "feePctDay": fee_pct_day,
        "swaps": {"1h": swaps_1h},
        "chg": chg,
        "txns": {
            "1h": {"buys": int(t1.get("buys") or 0), "sells": int(t1.get("sells") or 0)},
            "24h": {"buys": int(t24.get("buys") or 0), "sells": int(t24.get("sells") or 0)},
        },
        "ageHours": age_h,
        "url": f"https://dexscreener.com/bsc/{addr}",
    }


def _ds_bsc_boost_rows(now: float) -> list[dict]:
    """Fetch trending/boosted BSC shitcoins from DexScreener and return their V3 USDT pools."""
    from .adapters.base import http_json
    mints: list[str] = []
    seen_m: set[str] = set()
    for ep in ("https://api.dexscreener.com/token-boosts/top/v1", "https://api.dexscreener.com/token-profiles/latest/v1"):
        try:
            arr = http_json(ep, timeout=10)
            for item in (arr if isinstance(arr, list) else []):
                if str(item.get("chainId") or "").lower() == "bsc":
                    addr = str(item.get("tokenAddress") or "").lower()
                    if addr.startswith("0x") and len(addr) == 42 and addr not in seen_m:
                        seen_m.add(addr)
                        mints.append(addr)
        except Exception:
            continue
    out: list[dict] = []
    for i in range(0, min(len(mints), 60), 30):
        batch = ",".join(mints[i:i + 30])
        try:
            pairs = http_json(f"https://api.dexscreener.com/tokens/v1/bsc/{batch}", timeout=12)
        except Exception:
            continue
        for p in (pairs if isinstance(pairs, list) else []):
            labels = [str(x).lower() for x in (p.get("labels") or [])]
            if not any("v3" in x for x in labels):
                continue
            bt, qt = p.get("baseToken") or {}, p.get("quoteToken") or {}
            baddr, qaddr = (bt.get("address") or "").lower(), (qt.get("address") or "").lower()
            if _BSC_USDT not in (baddr, qaddr):
                continue
            if baddr == _BSC_USDT:
                bt, qt = qt, bt
            addr = (p.get("pairAddress") or "").lower()
            if not addr:
                continue
            tvl = float((p.get("liquidity") or {}).get("usd") or 0) or None
            vol = p.get("volume") or {}
            v5, v1, v6, v24 = (float(vol.get(k) or 0) for k in ("m5", "h1", "h6", "h24"))
            lp_fee_pct = 0.25
            for lb in labels:
                if lb.endswith("%"):
                    try:
                        lp_fee_pct = float(lb[:-1])
                    except ValueError:
                        pass
            f5, f1, f6, f24 = (v * lp_fee_pct / 100.0 for v in (v5, v1, v6, v24))
            mcap = float(p.get("marketCap") or p.get("fdv") or 0) or None
            age_h = ((now * 1000 - float(p["pairCreatedAt"])) / 3_600_000) if p.get("pairCreatedAt") else None
            tx = p.get("txns") or {}
            t1 = tx.get("h1") or {}
            chg = p.get("priceChange") or {}
            out.append({
                "chain": "bnb", "pool": addr, "token": (bt.get("address") or "").lower(), "quote": _BSC_USDT,
                "symbol": bt.get("symbol") or "?", "quoteSymbol": "USDT",
                "dex": "pcs-v3" if "pancake" in str(p.get("dexId") or "").lower() else "uni-v3",
                "lpFeePct": lp_fee_pct, "tvlUsd": tvl, "mcapUsd": mcap,
                "volMcap24h": (v24 / mcap) if (v24 and mcap) else None,
                "feePace24h": (f24 / tvl * 100) if tvl else None,
                "priceUsd": float(p.get("priceUsd") or 0) or None,
                "vol": {"5m": v5, "1h": v1, "6h": v6, "24h": v24},
                "fees": {"5m": f5, "1h": f1, "6h": f6, "24h": f24},
                "feePctDay": {"5m": (f5 / tvl * 100 * 288) if tvl else None, "1h": (f1 / tvl * 100 * 24) if tvl else None,
                              "6h": (f6 / tvl * 100 * 4) if tvl else None, "24h": (f24 / tvl * 100) if tvl else None},
                "swaps": {"1h": int(t1.get("buys") or 0) + int(t1.get("sells") or 0)},
                "chg": {"5m": chg.get("m5"), "1h": chg.get("h1"), "6h": chg.get("h6"), "24h": chg.get("h24")},
                "txns": {"1h": t1, "24h": tx.get("h24") or {}},
                "ageHours": age_h, "url": p.get("url") or f"https://dexscreener.com/bsc/{addr}",
            })
    return out


def bnb_pools(cfg: dict, force: bool = False) -> dict | None:
    """Full BSC V3 USDT shitcoin scanner: GeckoTerminal (PancakeSwap V3 + Uni V3 + Trending + New + USDT pools) + DexScreener Boosts."""
    if _offline():
        return None
    import concurrent.futures
    from .adapters.base import http_json, mark_clones, ping_payload, rank_ping
    from .core import filters as core_filters

    now = time.time()
    size_usd = core_filters.planned_size_usd(cfg)
    gt_base = "https://api.geckoterminal.com/api/v2/networks/bsc"
    gt_urls = [
        f"{gt_base}/dexes/pancakeswap-v3-bsc/pools?page=1&sort=h24_volume_usd_desc",
        f"{gt_base}/dexes/pancakeswap-v3-bsc/pools?page=2&sort=h24_volume_usd_desc",
        f"{gt_base}/dexes/pancakeswap-v3-bsc/pools?page=3&sort=h24_volume_usd_desc",
        f"{gt_base}/dexes/uniswap-bsc/pools?page=1&sort=h24_volume_usd_desc",
        f"{gt_base}/dexes/uniswap-bsc/pools?page=2&sort=h24_volume_usd_desc",
        f"{gt_base}/dexes/uniswap-v4-bsc/pools?page=1&sort=h24_volume_usd_desc",
        f"{gt_base}/dexes/uniswap-v4-bsc/pools?page=2&sort=h24_volume_usd_desc",
        f"{gt_base}/trending_pools?page=1",
        f"{gt_base}/trending_pools?page=2",
        f"{gt_base}/new_pools?page=1",
        f"{gt_base}/tokens/{_BSC_USDT}/pools?page=1&sort=h24_volume_usd_desc",
        f"{gt_base}/tokens/{_BSC_USDT}/pools?page=2&sort=h24_volume_usd_desc",
    ]

    def _fetch_gt(u: str) -> list[dict]:
        try:
            j = http_json(u, timeout=12)
            return j.get("data") if isinstance(j, dict) else []
        except Exception:
            return []

    by_pool: dict[str, dict] = {}
    with concurrent.futures.ThreadPoolExecutor(max_workers=6) as ex:
        gt_futs = [ex.submit(_fetch_gt, u) for u in gt_urls]
        ds_fut = ex.submit(_ds_bsc_boost_rows, now)
        for f in gt_futs:
            for item in f.result():
                row = _parse_gt_bsc_pool(item, now)
                if row and row["pool"] not in by_pool:
                    by_pool[row["pool"]] = row
        for row in ds_fut.result():
            if row["pool"] not in by_pool:
                by_pool[row["pool"]] = row

    rows = list(by_pool.values())
    mark_clones(rows)
    for r in rows:
        r["verdict"] = core_filters.evaluate(r, cfg, now, size_usd=size_usd)
    ping_rows = rank_ping(rows, cfg)
    rows.sort(key=lambda r: ((r.get("feePctDay") or {}).get("1h") or -1), reverse=True)
    return {
        "chain": "bnb",
        "t": now,
        "rows": rows[: int(cfg.get("scan", {}).get("maxPools") or 200)],
        "ping": ping_payload(ping_rows, cfg),
        "pingCfg": cfg["ping"],
        "sizeUsd": size_usd,
        "maxPositionUsd": core_filters.max_position_usd(cfg),
        "ethUsd": None,
        "index": {"pools": len(rows), "coverageHours": 24.0, "swaps": sum(int((r.get("swaps") or {}).get("1h") or 0) for r in rows)},
    }


def bnb_search(term: str, cached_rows: list[dict], cfg: dict) -> list[dict]:
    """Fast BNB Chain search: instant in-memory filter + on-demand GeckoTerminal/DexScreener V3 USDT lookup."""
    t_low = term.lower()
    hit = [r for r in cached_rows if not t_low or t_low in f"{r.get('symbol')} {r.get('token')} {r.get('pool')}".lower()]
    if term and not _offline() and (len(hit) < 3 or (term.startswith("0x") and len(term) == 42)):
        try:
            import urllib.parse
            from .adapters.base import http_json
            now = time.time()
            seen = {r.get("pool") for r in hit}
            gt_url = f"https://api.geckoterminal.com/api/v2/search/pools?query={urllib.parse.quote(term)}&network=bsc&page=1"
            j = http_json(gt_url, timeout=10)
            for item in (j.get("data") if isinstance(j, dict) else []):
                row = _parse_gt_bsc_pool(item, now)
                if row and row["pool"] not in seen:
                    row["verdict"] = {"level": "OPEN", "score": 0, "reasons": [], "info": [], "gatesFailed": [], "flags": []}
                    hit.append(row)
                    seen.add(row["pool"])
        except Exception:
            pass
    return hit[:50]


def execute_bnb(action: str, body: dict, wallet: str, cfg: dict, on_step=None) -> dict:
    """Dispatch BNB Chain trade commands through bnb_v3.mjs (PancakeSwap V3 / Uniswap V3 / KyberSwap BSC)."""
    if _offline():
        return {"ok": True, "dryRun": True, "practice": True, "chain": "bnb", "action": action, "note": "offline practice"}
    load_env(reload=True)
    prac = practice_mode()
    owner = wallet or os.environ.get("BNB_WALLET", "").strip()
    if not prac and not (os.environ.get("BNB_PRIVATE_KEY") or "").strip():
        return _unsent("Wallet trading belum siap. Cek konfigurasi wallet.")
    extra = ["--dry-run", "--owner", owner or "0x0000000000000000000000000000000000000001"] if prac else []

    def _resolve_ids() -> tuple[str, list[str]]:
        pool = str(body.get("pool") or "")
        ids = [str(x) for x in (body.get("ids") or []) if x]
        if (not pool or not ids) and (body.get("id") or pool) and owner:
            try:
                pf = bnb_portfolio(owner, cfg) or {}
            except RuntimeError:                         # nothing is sent yet, so the caller can say exactly that
                pf = {}
            gid = str(body.get("id") or "")
            for r in pf.get("rows") or []:
                if (r.get("id") == gid if gid else pool and str(r.get("pool") or "").lower() == pool.lower()):
                    pool = pool or r["pool"]
                    ids = ids or [str(p["tokenId"]) for p in r.get("positions") or [] if p.get("tokenId")]
                    break
        return pool, ids

    def _track_v4(res: dict, dep_usd: float | None = None, kind: str | None = None) -> dict:
        if res.get("ok") and not res.get("dryRun") and res.get("positions"):
            pos_ids = [str(x) for x in res["positions"]]
            dex_name = str(res.get("dex") or "")
            dex_key = "uni-v4" if dex_name == "Uniswap v4" else ("uni-v3" if dex_name == "Uniswap v3" else "pcs-v3")
            res.setdefault("newId", f"bnb-{dex_key}-{pos_ids[0]}")
            if dex_name == "Uniswap v4" and owner:
                _save_bnb_v4_ids(owner, pos_ids, replace=False)
            d_val = res.get("depositUsd") if res.get("depositUsd") is not None else dep_usd
            _record_bnb_open(pos_ids, float(d_val) if d_val else None, kind=kind)
        return res

    if action == "open":
        pos = cfg["position"]
        usd_val = float(body["usd"])
        args = ["--action", "open", "--pool", str(body["pool"]), "--usd", str(usd_val),
                "--slices", str(int(body.get("slices") or pos["ladderSlices"])),
                "--top", str(_bnb_top(body.get("top") if body.get("top") is not None else pos["rangeTopPct"])),
                "--bottom", str(abs(float(body.get("bottom") or pos["rangeBottomPct"])))]
        return _track_v4(_run_bnb_node(args + extra, timeout=600, on_step=on_step), dep_usd=usd_val, kind="ladder")

    if action == "tight-open":
        usd_val = float(body["usd"])
        args = ["--action", "tight-open", "--pool", str(body["pool"]), "--usd", str(usd_val),
                "--width", str(float(body.get("widthPct") or 2)),
                "--slippage-bps", str(int(body.get("slippageBps") or 100))]
        return _track_v4(_run_bnb_node(args + extra, timeout=600, on_step=on_step), dep_usd=usd_val, kind="tight")

    if action in ("close", "claim", "closeswap", "reenter"):
        pool, ids = _resolve_ids()
        if not pool or not ids:
            return _unsent("posisi BNB tidak ketemu (refresh portfolio dulu)")
        args = ["--action", action, "--pool", pool, "--ids", ",".join(ids),
                "--slippage", str(float(body.get("slippage") or cfg["trade"].get("slippagePct", 1)))]
        args += ["--maxloss", str(cfg["trade"]["maxLossPct"])]
        fee_seen = _last_bnb_fees(ids) if action == "claim" else None
        res = _run_bnb_node(args + extra, timeout=600, on_step=on_step)
        if action == "reenter":
            return _track_v4(res, kind="ladder")
        if action == "claim" and res.get("ok") and not res.get("dryRun"):
            c_usd = res.get("claimedUsd") if res.get("claimedUsd") is not None else body.get("feesUsd") or fee_seen
            if c_usd:
                _record_bnb_claim(ids, float(c_usd))
        return res

    if action == "flip":
        pool, ids = _resolve_ids()
        if not pool or not ids:
            return _unsent("posisi BNB tidak ketemu (refresh portfolio dulu)")
        to = str(body.get("to") or "ask")
        args = ["--action", "flip", "--pool", pool, "--ids", ",".join(ids), "--to", to]
        # The new position keeps the deposit of the old one, as on Elysium and Solana. Without it the value of the
        # moment counts as the deposit and the stop loss never sees a loss.
        meta = _load_bnb_meta()
        known = [meta.get(i) or {} for i in ids]
        dep = sum(float(m.get("depositUsd") or 0) for m in known) if all(m.get("depositUsd") for m in known) else None
        claimed = sum(float(m.get("claimedUsd") or 0) for m in known)
        res = _track_v4(_run_bnb_node(args + extra, timeout=600, on_step=on_step), dep_usd=dep or float(body.get("depositUsd") or 0) or None,
                        kind="ask" if to == "ask" else "ladder")
        if res.get("ok") and not res.get("dryRun") and claimed:
            _record_bnb_claim([str(x) for x in res.get("positions") or []], claimed)
        return res

    if action == "swap":
        tok = str(body.get("token") or "").strip()
        pct = float(body.get("pct") or 100)
        args = ["--action", "swap", "--token", tok, "--amount", body.get("_raw") or ("all" if pct >= 100 else f"{pct:g}%"),
                "--slippage", str(float(body.get("slippage") or cfg["trade"].get("slippagePct", 1)))]
        if body.get("_raw"):
            args += ["--raw", body["_raw"]]
        return _run_bnb_node(args + extra, timeout=300, on_step=on_step)

    if action == "cleanup":
        args = ["--action", "cleanup", "--tokens", json.dumps(body.get("tokens") or []),
                "--minusd", str(float(body.get("minusd") or 1)),
                "--slippage", str(float(body.get("slippage") or cfg["trade"].get("slippagePct", 1)))]
        return _run_bnb_node(args + extra, timeout=600, on_step=on_step)

    return _unsent(f"aksi BNB '{action}' belum didukung")


_SERIES_CACHE: dict[str, dict] = {}


def depth_from_row(row: dict) -> dict:
    """Build exact depthChart() segments payload from a portfolio position row (works for RH, BNB, Solana)."""
    import math
    now = time.time()
    positions = row.get("positions") or []
    ranges: list[list[int]] = []
    raw_segs: list[tuple[int, int, float]] = []
    cur_tick = row.get("tick")

    if cur_tick is not None:
        cur_tick = int(cur_tick)
        for p in positions:
            lo = p.get("tickLower") if p.get("tickLower") is not None else row.get("tickLower")
            hi = p.get("tickUpper") if p.get("tickUpper") is not None else row.get("tickUpper")
            if lo is None or hi is None or int(hi) <= int(lo):
                continue
            lo_i, hi_i = int(lo), int(hi)
            L = float(p.get("liquidity") or 1)
            if L <= 0:
                L = 1.0
            ranges.append([lo_i, hi_i])
            raw_segs.append((lo_i, hi_i, L))
    elif row.get("rangeMin") and row.get("rangeMax") and row.get("price"):
        # Price-based (Solana Meteora DLMM): map prices to log-1.0001 tick space
        to_t = lambda px: int(round(math.log(max(float(px), 1e-18)) / math.log(1.0001)))
        cur_tick = to_t(row["price"])
        lo_i, hi_i = sorted((to_t(row["rangeMin"]), to_t(row["rangeMax"])))
        if hi_i <= lo_i:
            hi_i = lo_i + 100
        ranges.append([lo_i, hi_i])
        raw_segs.append((lo_i, hi_i, max(1.0, float(row.get("valueUsd") or 100))))

    if not raw_segs or cur_tick is None:
        return {"ok": False, "error": "range posisi belum tersedia untuk depth chart", "t": now}

    # Merge into disjoint tick segments with summed liquidity L
    pts = sorted({t for a, b, _ in raw_segs for t in (a, b)})
    segments = []
    mine_active = 0.0
    for i in range(len(pts) - 1):
        a, b = pts[i], pts[i + 1]
        if b <= a:
            continue
        L_sum = sum(L for sa, sb, L in raw_segs if sa <= a and sb >= b)
        if L_sum > 0:
            segments.append({"a": a, "b": b, "L": L_sum})
            if a <= cur_tick < b:
                mine_active += L_sum

    lo_all = min([cur_tick] + [r[0] for r in ranges])
    hi_all = max([cur_tick] + [r[1] for r in ranges])
    pad = max(200, int((hi_all - lo_all) * 0.15))
    return {
        "ok": True,
        "t": now,
        "lo": lo_all - pad,
        "hi": hi_all + pad,
        "tick": cur_tick,
        "segments": segments,
        "ranges": ranges,
        "mine": mine_active,
        "sharePct": None,
        "clipped": False,
    }


def depth_for(chain_id: str, wallet: str, gid: str, get_pf_fn) -> dict:
    """Return liquidity depth chart payload for ANY chain (Elysium, RH, BNB, Solana)."""
    if chain_id == "elysium":
        eng = ensure_elysium()
        if eng is not None:
            return eng.depth_of(wallet, gid)
    pf = get_pf_fn(chain_id, wallet, force=False) if callable(get_pf_fn) else {}
    row = next((r for r in (pf.get("rows") or []) if r.get("id") == gid), None)
    if row is None:
        return {"ok": False, "error": "posisi tidak ketemu di portfolio", "t": time.time()}
    return depth_from_row(row)


def series_for(chain_id: str, pool: str) -> dict:
    """Return 5m price+volume sparkChart points [{t, px, vol}] for ALL 4 chains."""
    pid = (pool or "").strip()
    if chain_id == "elysium":
        eng = ensure_elysium()
        if eng and eng.STATE.get("ix"):
            return {"pool": pid.lower(), "points": eng.STATE["ix"].series(pid.lower())}
    elif chain_id == "rh":
        eng = ensure_rh()
        if eng and eng.STATE.get("ix") and hasattr(eng.STATE["ix"], "series"):
            return {"pool": pid.lower(), "points": eng.STATE["ix"].series(pid.lower())}
    elif chain_id in ("bnb", "solana", "ink", "xlayer") and pid and not _offline():
        ckey = f"{chain_id}:{pid}"
        hit = _SERIES_CACHE.get(ckey)
        if hit and time.time() - hit["t"] < 120:
            return hit["data"]
        net = {"bnb": "bsc", "xlayer": "x-layer"}.get(chain_id, chain_id)
        try:
            from .adapters.base import http_json
            url = f"https://api.geckoterminal.com/api/v2/networks/{net}/pools/{pid}/ohlcv/minute?aggregate=5&limit=72"
            j = http_json(url, timeout=10)
            ohlcv = (((j or {}).get("data") or {}).get("attributes") or {}).get("ohlcv_list") or []
            pts = [{"t": int(c[0]), "px": float(c[4]), "vol": float(c[5])} for c in reversed(ohlcv) if len(c) >= 6]
            data = {"pool": pid, "points": pts}
            _SERIES_CACHE[ckey] = {"t": time.time(), "data": data}
            return data
        except Exception:
            pass
    return {"pool": pid, "points": []}


_POOL_APY_CACHE: dict[str, dict] = {}


def _fetch_single_pool_apy(chain_id: str, pool: str, lp_fee_pct: float | None) -> dict | None:
    """On-demand live 1h & 24h pool fee%/day lookup when a portfolio position's pool isn't in the cached top scan."""
    if _offline() or not pool:
        return None
    ckey = f"{chain_id}:{pool.lower()}"
    now = time.time()
    cached = _POOL_APY_CACHE.get(ckey)
    if cached and now - cached["t"] < 60:
        return cached["data"]
    from .adapters.base import http_json
    out = None
    try:
        if chain_id in ("bnb", "ink", "xlayer"):
            j = http_json(f"https://api.geckoterminal.com/api/v2/networks/{ {'bnb': 'bsc', 'xlayer': 'x-layer'}.get(chain_id, chain_id) }/pools/{pool.lower()}", timeout=8)
            a = ((j or {}).get("data") or {}).get("attributes") or {}
            tvl = float(a.get("reserve_in_usd") or 0)
            vol = a.get("volume_usd") or {}
            v1, v24 = float(vol.get("h1") or 0), float(vol.get("h24") or 0)
            fee = float(lp_fee_pct or (0.25 if chain_id == "bnb" else 0))     # Ink and X Layer have real 0% pools
            if tvl > 0:
                out = {
                    "d1h": (v1 * (fee / 100.0) / tvl) * 100.0 * 24.0,
                    "d24h": (v24 * (fee / 100.0) / tvl) * 100.0,
                    "v24": v24,
                    "tvl": tvl,
                }
        elif chain_id == "solana":
            j = http_json(f"https://dlmm-api.meteora.ag/pair/{pool}", timeout=8)
            if isinstance(j, dict):
                tvl = float(j.get("liquidity") or 0)
                f24 = float(j.get("fees_24h") or 0)
                v24 = float(j.get("trade_volume_24h") or 0)
                d24 = (f24 / tvl * 100.0) if tvl > 0 and f24 > 0 else (float(j.get("apr") or 0) or None)
                d1h = None
                try:
                    g = http_json(f"https://api.geckoterminal.com/api/v2/networks/solana/pools/{pool}", timeout=6)
                    ga = ((g or {}).get("data") or {}).get("attributes") or {}
                    gtvl = float(ga.get("reserve_in_usd") or tvl or 0)
                    gv1 = float(((ga.get("volume_usd") or {}).get("h1")) or 0)
                    fee = float(lp_fee_pct or j.get("base_fee_percentage") or 0.2)
                    if gtvl > 0 and gv1 > 0:
                        d1h = (gv1 * (fee / 100.0) / gtvl) * 100.0 * 24.0
                except Exception:
                    pass
                out = {"d1h": d1h, "d24h": d24, "v24": v24, "tvl": tvl}
        else:
            ds_chain = {"elysium": "elysium", "rh": "robinhood"}.get(chain_id)
            if ds_chain:
                j = http_json(f"https://api.dexscreener.com/latest/dex/pairs/{ds_chain}/{pool.lower()}", timeout=8)
                pair = ((j or {}).get("pairs") or [None])[0] or (j or {}).get("pair")
                if isinstance(pair, dict):
                    tvl = float(((pair.get("liquidity") or {}).get("usd")) or 0)
                    vol = pair.get("volume") or {}
                    v1, v24 = float(vol.get("h1") or 0), float(vol.get("h24") or 0)
                    fee = float(lp_fee_pct or 0.3)
                    if tvl > 0:
                        out = {
                            "d1h": (v1 * (fee / 100.0) / tvl) * 100.0 * 24.0,
                            "d24h": (v24 * (fee / 100.0) / tvl) * 100.0,
                            "v24": v24,
                            "tvl": tvl,
                        }
    except Exception:
        out = None
    _POOL_APY_CACHE[ckey] = {"t": now, "data": out}
    return out


def enrich_portfolio_apy(chain_id: str, pf: dict, cached_pools: dict | None = None) -> dict:
    """Attach real-time 24h & 1h pool fee%/day and APY onto every portfolio row across all 4 chains."""
    rows = pf.get("rows") or []
    if not rows:
        return pf
    by_pool = {
        str(r.get("pool") or "").lower(): r
        for r in ((cached_pools or {}).get("rows") or [])
        if r.get("pool")
    }
    for p in rows:
        pid_raw = str(p.get("pool") or "")
        pid = pid_raw.lower()
        if not pid:
            continue
        d1h = d24h = v24 = tvl = None
        hit = by_pool.get(pid)
        if hit:
            fpd = hit.get("feePctDay") or {}
            vol = hit.get("volUsd") or {}
            d1h = fpd.get("1h")
            d24h = fpd.get("24h")
            v24 = vol.get("24h")
            tvl = hit.get("tvlUsd")
            if p.get("lpFeePct") in (None, 0) and hit.get("lpFeePct") is not None:
                p["lpFeePct"] = hit["lpFeePct"]
            if p.get("mcapUsd") is None and hit.get("mcapUsd"):
                mcap = float(hit["mcapUsd"])
                p["mcapUsd"] = round(mcap, 2)
                px, r_min, r_max = p.get("price") or p.get("priceUsd"), p.get("rangeMin"), p.get("rangeMax")
                if px and float(px) > 0:
                    if r_min is not None and p.get("capLo") is None:
                        p["capLo"] = round(mcap * (float(r_min) / float(px)), 2)
                    if r_max is not None and p.get("capHi") is None:
                        p["capHi"] = round(mcap * (float(r_max) / float(px)), 2)
        if d24h is None:
            live = _fetch_single_pool_apy(chain_id, pid_raw, p.get("lpFeePct"))
            if live:
                if d1h is None:
                    d1h = live.get("d1h")
                d24h = live.get("d24h")
                v24 = v24 if v24 is not None else live.get("v24")
                tvl = tvl if tvl is not None else live.get("tvl")
        p["poolFeeDay1h"] = round(float(d1h), 2) if d1h is not None else None
        p["poolFeeDay24h"] = round(float(d24h), 2) if d24h is not None else None
        p["poolApy24h"] = round(float(d24h) * 365.0, 1) if d24h is not None else None
        p["poolVol24h"] = round(float(v24), 2) if v24 is not None else None
        p["poolTvlUsd"] = round(float(tvl), 2) if tvl is not None else None
        # Realized position fee yield (earned/day) + IL breakeven hours across all 4 chains
        tot_fees = float(p.get("feesUsd") or 0.0) + float(p.get("claimedUsd") or 0.0)
        dep = float(p.get("depositUsd") or p.get("valueUsd") or 0.0)
        hrs = float(p.get("heldHours") or 0.0)
        pnl_usd = float(p.get("pnlUsd") or 0.0)
        if dep > 0 and hrs >= 0.08 and tot_fees > 0:
            fph = tot_fees / hrs
            p["feePerHourUsd"] = round(fph, 4)
            p["realizedDayPct"] = round((tot_fees / dep) * (24.0 / hrs) * 100.0, 2)
            p["breakevenHours"] = round(abs(pnl_usd) / fph, 1) if pnl_usd < -0.01 and fph > 0 else None
        else:
            p["feePerHourUsd"] = None
            p["realizedDayPct"] = None
            p["breakevenHours"] = None
    return pf


def start_background_boot() -> None:
    """Warm up Elysium, RH, and Solana engines in background threads so server startup is instant."""
    if _offline():
        return
    for fn, name in ((ensure_elysium, "elysium"), (ensure_rh, "rh"), (ensure_solana, "solana")):
        def _run(f=fn, n=name):
            try:
                f()
            except Exception as exc:
                print(f"[engine:{n}] init deferred: {exc}", flush=True)
        threading.Thread(target=_run, daemon=True).start()

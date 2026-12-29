"""Tells the owner about pools that pay a lot in fees, on every chain. Information only: it never opens anything.

A pool counts when the last hour AND the last 24 hours both pay at least the owner's limit, so one lucky hour stays
quiet. Each token is told once. It is told again only when its fee has grown well past what was told before.
"""
from __future__ import annotations

import json
import threading
import time
from pathlib import Path

from . import backlog, chains, execution, notify

KEEP, FORGET, AGAIN_SEC = 60, 7 * 86400, 3600
NUMBERS = {"minFeePctDay": (10.0, 0.5, 1000.0, "Fee per hari"), "minTvlUsd": (5000.0, 0.0, 1e9, "TVL minimal"), "againX": (1.5, 1.1, 20.0, "Kabarin lagi")}
SWITCHES = ("enabled", "phone", "requireGates")
SEEN, WORDS = ("OPEN", "CAREFUL"), {"OPEN": "lolos cek", "CAREFUL": "lolos, ada catatan"}
PINGED = ("elysium", "rh")                                  # their engines send every new PING pool to the phone
_lock = threading.Lock()


def _num(v) -> float | None:
    if isinstance(v, bool) or v is None:
        return None
    try:
        out = float(v)
    except (TypeError, ValueError):
        return None
    return out if out == out and abs(out) != float("inf") else None


def clean(body: dict) -> dict:
    out = {}
    for k, (default, lo, hi, name) in NUMBERS.items():
        v = _num(body.get(k, default))
        if v is None or not lo <= v <= hi:
            raise ValueError(f"{name} harus angka antara {lo:g} dan {hi:,.0f}.")
        out[k] = v
    for k in SWITCHES:
        out[k] = body.get(k, True) is True
    want = body.get("chains", chains.ALL_CHAINS)
    out["chains"] = [c for c in chains.ALL_CHAINS if isinstance(want, (list, tuple)) and c in want]
    return out


def _load(data) -> dict:
    try:
        got = json.loads((Path(data) / "pool_alerts.json").read_text())
    except (OSError, ValueError):
        got = {}
    got = got if isinstance(got, dict) else {}
    try:
        cfg = clean(got.get("config") or {})
    except (ValueError, AttributeError):
        cfg = clean({})
    return {"config": cfg, "told": got.get("told") or {}, "items": got.get("items") or [], "last": int(got.get("last") or 0)}


def _save(data, book: dict) -> None:
    Path(data).mkdir(parents=True, exist_ok=True)
    execution.write(Path(data) / "pool_alerts.json", book)


def view(data) -> dict:
    with _lock:
        book = _load(data)
    return {"ok": True, "config": book["config"], "items": book["items"], "last": book["last"], "phone": notify.channels()}


def configure(data, body: dict) -> dict:
    with _lock:
        book = _load(data)
        book["config"] = clean({**book["config"], **{k: body[k] for k in (*NUMBERS, *SWITCHES, "chains") if k in body}})
        _save(data, book)
    return view(data)


def hits(rows: list[dict], cfg: dict) -> list[dict]:
    """The pools that meet the owner's limits, one per token, best 24 hours first."""
    best: dict[str, dict] = {}
    for r in rows or []:
        fee = r.get("feePctDay") or {}
        h1, h24, tvl = _num(fee.get("1h")), _num(fee.get("24h")), _num(r.get("tvlUsd"))
        h24 = _num(r.get("feePace24h")) if h24 is None else h24
        level = (r.get("verdict") or {}).get("level")
        if not r.get("pool") or r.get("clone") or None in (h1, h24, tvl):
            continue
        if min(h1, h24) < cfg["minFeePctDay"] or tvl < cfg["minTvlUsd"] or (cfg["requireGates"] and level not in SEEN):
            continue
        key = str(r.get("token") or r["pool"]).lower()
        if key not in best or h24 > best[key]["fee24h"]:
            best[key] = {"key": key, "pool": r["pool"], "symbol": str(r.get("symbol") or r["pool"])[:24], "fee1h": round(h1, 1),
                         "fee24h": round(h24, 1), "tvlUsd": round(tvl), "level": level}
    return sorted(best.values(), key=lambda x: -x["fee24h"])


def check(data, chain: str, rows: list[dict], now: float | None = None) -> list[dict]:
    """Look at one fresh scan. Returns what is new and keeps it for the app."""
    now = time.time() if now is None else now
    with _lock:
        book = _load(data)
        cfg = book["config"]
        # A token that stayed away for a week counts as new again.
        told = {k: v for k, v in book["told"].items() if now - v.get("seen", v["t"]) < FORGET}
        if not cfg["enabled"] or chain not in cfg["chains"]:
            return []
        new = []
        for h in hits(rows, cfg):
            key = f"{chain}:{h.pop('key')}"
            was = told.get(key)
            grown = was and h["fee24h"] >= was["fee"] * cfg["againX"] and now - was["t"] >= AGAIN_SEC
            if was and not grown:
                was["seen"] = now
                continue
            told[key] = {"fee": h["fee24h"], "t": now, "seen": now}
            book["last"] += 1
            new.append({"id": book["last"], "t": now, "chain": chain, "again": bool(was), **h})
        changed = told != book["told"] or any(v.get("seen") == now for v in told.values())
        book["told"] = told
        book["items"] = (new + book["items"])[:KEEP]
        if changed:
            _save(data, book)
        return new


def text(chain: str, new: list[dict]) -> str:
    lines = [f"Pool fee tinggi di {chains.get_chain(chain)['name']}"]
    for x in new[:8]:
        lines.append(f"{x['symbol']}{' (naik lagi)' if x['again'] else ''}: {x['fee24h']:g}% per hari dari 24 jam, {x['fee1h']:g}% dari 1 jam terakhir. "
                     f"TVL ${x['tvlUsd']:,.0f}, {WORDS.get(x['level'], 'belum lolos cek')}")
    if len(new) > 8:
        lines.append(f"dan {len(new) - 8} lagi di LP Terminal")
    return "\n".join(lines)


def saw(data, chain: str, fresh: dict) -> None:
    """After every scan. Nothing here may stop the scan, and the message to the phone goes out on its own."""
    try:
        new = check(data, chain, fresh.get("rows") or [])
        if chain in PINGED:                                   # the phone has these from PING already
            pinged = {r.get("pool") for r in (fresh.get("ping") or {}).get("rows") or []}
            new = [x for x in new if x["pool"] not in pinged]
        if new and _load(data)["config"]["phone"]:
            threading.Thread(target=notify.send, args=(text(chain, new),), daemon=True, name="pool-alert").start()
    except Exception as exc:
        backlog.error("alert pool", chain, exc)

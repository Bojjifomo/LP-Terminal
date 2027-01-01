"""Auto rules per position: take profit, stop loss, and what to do when the price leaves the range.

One rule belongs to one portfolio row (a group from groups.py), so two positions in the
same pool can have different rules. This module decides; it never talks to the chain.
The web process calls `run_once` with the portfolio it just read and an `execute` callback.

What a rule can do:
  exit       close the position and sell the token back to the quote (TP, SL, or range exit)
  reentry    close, sell the token back to the quote, re-open the same shape (same widths,
             quote-only) next to the current price

Guard rails, all in data/auto.json and editable from the page:
  holdSec        how long the price must stay outside before a range action fires
  cooldownSec    minimum gap between two actions on the same position
  maxPerDay      range actions per position per UTC day
  maxNotionalUsd positions worth more than this are left alone
  paused         stops everything

Bid-ask flip (from DLMM Flip Terminal), per rule: off / alert / auto.
  bid  = what this terminal opens (quote-only). The price falls through the whole of it, so it holds
         only token: flip = close and re-open that token, unsold, as the same shape just ABOVE the price.
  ask  = such a token-only position. The price runs up through it, so it holds only quote again:
         flip = close and re-open the quote as the same shape just BELOW the price.
  The same hold time, cooldown and daily cap as the range actions. While flip is on it replaces the
  "below" action of a bid; an ask only ever flips back (its resting place is below the price).
  alert = say so once and show the button; auto = send it. An ask left below the price for
  staleAskHours is reported once (no fees down there).

A take profit, stop loss, trailing or breakeven stop must close, or say that it cannot:
  two readings   one odd price never closes a position: the second reading comes right after the first
  keeps trying   a try that sent nothing is repeated, a little later each time, also after three failures
  trouble        the rule notes why it cannot watch or close, the card shows it and the phone gets an alert

A PnL alert (alertUp / alertDown) only tells the phone. It never closes anything, needs the same answer from two checks
in a row, and is said once until its limit is changed.

A rule belongs to the position it was set on. A re-entry, a flip, or a new position in the same pool
starts with everything off, also when it was opened outside this terminal: the PnL of the new position
starts at zero, so an old take profit could close it while the whole trade is still at a loss.

A step that fails before anything was sent is retried after the cooldown, three times.
A cycle that stopped half way (close went through, swap or mint did not) is never retried:
the rule goes to "attention" and waits for you.
"""
from __future__ import annotations

import datetime
import json
import math
import threading
from pathlib import Path

FILE = "auto.json"
LOG = "auto_log.jsonl"
ACTIONS = ("hold", "reentry", "close")
FLIP_MODES = ("off", "alert", "auto")
_ALIAS = {"rebalance": "reentry"}      # rules saved before re-entry replaced the two-sided rebalance
CLAIM_MODES = ("off", "claim", "claim_swap")
MAX_FAILS = 3
STOPS = ("tp", "sl", "trailDrop", "beAt")            # the parts that close a position on its PnL
STOP_TRIGGERS = ("tp", "sl", "trail", "be")
ALERTS = (("up", "alertUp"), ("down", "alertDown"))  # these only tell the phone
ALERT_TRIES, ALERT_RETRY_SEC = 3, 300
JUMP_PCT = 5.0          # two readings further apart than this (in PnL points) need a third one
READ_AGREE_SEC = 300    # a hit at the check before this one counts as the first reading
BLIND_ALERT_SEC, HIT_ALERT_SEC, ALERT_AGAIN_SEC = 180, 45, 1800
RETRY_SEC = 35          # just over the pause of the RPC circuit breaker
GROW_SEC = 180          # a ladder can show up slice by slice right after its rule was set
NEW_OFF = "Posisi baru, semua auto dimatiin. Nyalain lagi kalau mau."

DEFAULT_GLOBAL = {
    "paused": False,
    "holdSec": 120,
    "cooldownSec": 600,
    "maxPerDay": 6,
    "maxNotionalUsd": 2000.0,
    "slippageBps": 100,
    "staleAskHours": 12,
    "reentryAbovePct": 5.0,
    "respectEntryCheck": True,
    "claimCooldownSec": 1800,
    "claimMinSwapUsd": 3.0,
    "claimSkipNearExitPct": 0.5,
}
_LIMITS = {
    "holdSec": (0, 86400, int),
    "cooldownSec": (30, 86400, int),
    "maxPerDay": (0, 96, int),
    "maxNotionalUsd": (1.0, 1_000_000.0, float),
    "slippageBps": (1, 1000, int),
    "staleAskHours": (1, 720, float),
    "reentryAbovePct": (0, 100, float),
    "claimCooldownSec": (60, 86400, int),
    "claimMinSwapUsd": (0.0, 10000.0, float),
    "claimSkipNearExitPct": (0.0, 10.0, float),
}


def _num(v, lo, hi, kind, default):
    try:
        x = float(v)
    except (TypeError, ValueError):
        return default
    if not math.isfinite(x):
        return default
    return kind(min(hi, max(lo, x)))


def _flag(v) -> bool:
    """A yes/no from JSON or a form: "0", "false", "off" and "" are no."""
    if isinstance(v, str):
        return v.strip().lower() not in ("", "0", "false", "off", "no")
    return bool(v)


def clean_global(changes: dict, current: dict | None = None) -> dict:
    g = dict(DEFAULT_GLOBAL)
    g.update({k: v for k, v in (current or {}).items() if k in DEFAULT_GLOBAL})
    for k, (lo, hi, kind) in _LIMITS.items():
        if k in (changes or {}):
            g[k] = _num(changes[k], lo, hi, kind, g[k])
    if "paused" in (changes or {}):
        g["paused"] = _flag(changes["paused"])
    if "respectEntryCheck" in (changes or {}):
        g["respectEntryCheck"] = _flag(changes["respectEntryCheck"])
    return g


def _pct(v, lo, hi):
    if v in (None, "", 0, "0", "off", False):
        return None
    try:
        x = float(v)
    except (TypeError, ValueError):
        return None
    return x if math.isfinite(x) and lo <= x <= hi else None


def clean_rule(body: dict) -> dict:
    """The user-set part of a rule. Anything out of bounds turns that part off."""
    sl = _pct(body.get("sl"), -99.0, 99.0)
    alert_down = _pct(body.get("alertDown"), -99.0, 99.0)
    side = lambda v: _ALIAS.get(v, v) if _ALIAS.get(v, v) in ACTIONS else "hold"
    trail_drop = _pct(body.get("trailDrop"), 0.1, 99.0)
    trail_start = _pct(body.get("trailStart"), 0.1, 1000.0) if trail_drop else None
    claim_mode = body.get("claimMode") if body.get("claimMode") in CLAIM_MODES else "off"
    claim_min = _pct(body.get("claimMinUsd"), 1.0, 100000.0) if claim_mode != "off" else None
    claim_tok = _pct(body.get("claimMaxTokenUsd"), 1.0, 100000.0) if claim_mode != "off" else None
    claim_hrs = _pct(body.get("claimEveryHours"), 0.5, 168.0) if claim_mode != "off" else None
    claim_above = _flag(body.get("claimOnAbove")) if claim_mode != "off" else False
    if claim_mode != "off" and not (claim_min or claim_tok or claim_hrs or claim_above):
        claim_mode = "off"
    return {
        "tp": _pct(body.get("tp"), 0.1, 1000.0),
        "sl": -abs(sl) if sl else None,
        "trailStart": trail_start,
        "trailDrop": trail_drop,
        "beAt": _pct(body.get("beAt"), 0.1, 1000.0),
        "alertUp": _pct(body.get("alertUp"), 0.1, 1000.0),
        "alertDown": -abs(alert_down) if alert_down else None,
        "above": side(body.get("above")), "below": side(body.get("below")),
        "flip": body.get("flip") if body.get("flip") in FLIP_MODES else "off",
        "claimMode": claim_mode,
        "claimMinUsd": claim_min,
        "claimMaxTokenUsd": claim_tok,
        "claimEveryHours": claim_hrs,
        "claimOnAbove": claim_above,
    }


def is_empty(rule: dict) -> bool:
    return (not rule.get("tp") and not rule.get("sl") and not rule.get("trailDrop") and not rule.get("beAt")
            and not any(rule.get(key) for _, key in ALERTS)
            and rule.get("above", "hold") == "hold" and rule.get("below", "hold") == "hold"
            and rule.get("flip", "off") == "off" and rule.get("claimMode", "off") == "off")


def has_stop(rule: dict) -> bool:
    return any(rule.get(k) for k in STOPS)


def next_wait(store: "Store", usual: float) -> float:
    """Sooner than usual while a stop cannot watch or has not closed yet."""
    rules = store.view()["rules"].values()
    return min(usual, RETRY_SEC) if any(r.get("status") == "armed" and r.get("trouble") for r in rules) else usual


def _day(now: float) -> str:
    return datetime.datetime.fromtimestamp(now, datetime.timezone.utc).strftime("%Y-%m-%d")


def position_ids(row: dict) -> list[str]:
    return sorted({str(p["tokenId"]) for p in row.get("positions") or [] if isinstance(p, dict) and p.get("tokenId")})


def next_to_price(row: dict) -> bool:
    """True when a single range already starts at the first grid line past the price.

    A re-entry would close it and mint the same ticks again. Needs the pool's tick spacing,
    which the portfolio only has for v4; without it this says False and the executor checks.
    """
    sp, tick = int(row.get("tickSpacing") or 0), row.get("tick")
    if sp <= 0 or tick is None or row.get("posCount", 1) != 1:
        return False
    if row.get("flip"):                                   # quote is token0: the range sits above the tick
        return row.get("tickLower") == -(-(tick + 1) // sp) * sp
    return row.get("tickUpper") == (tick // sp) * sp


def _token_fee_usd(row: dict, fees_usd: float) -> float:
    """Estimate USD value of the shitcoin (non-quote) portion of unclaimed fees."""
    if row.get("feesTokenUsd") is not None:
        return max(0.0, min(fees_usd, float(row["feesTokenUsd"])))
    qsym = str(row.get("quoteSymbol") or "").upper()
    if qsym in ("USDC", "USDG", "USDT") and row.get("feesQuote") is not None:
        q_usd = max(0.0, float(row["feesQuote"]))
        return max(0.0, fees_usd - q_usd)
    return fees_usd * 0.5


def decide_claim(rule: dict, row: dict, g: dict, now: float, patch: dict) -> dict | None:
    """Hybrid 3-trigger Auto Claim: total fee USD, shitcoin fee cap, time cap, or above-range harvest."""
    mode = rule.get("claimMode") or "off"
    if mode == "off":
        return None
    fees_usd = float(row.get("feesUsd") or 0.0)
    if fees_usd <= 0:
        return None
    pnl = row.get("pnlPct")
    near = float(g.get("claimSkipNearExitPct") or 0.5)
    # Smart skip: if position is almost at TP / trailing stop, let Close+Swap harvest fees in 1 tx
    if pnl is not None and near > 0:
        if rule.get("tp") and 0 < (rule["tp"] - pnl) <= near:
            return None
        tstop = patch.get("trailStopPct")
        if tstop is not None and 0 < (pnl - tstop) <= near:
            return None
    last_claim = float(rule.get("lastClaimAt") or 0)
    cd = int(g.get("claimCooldownSec") or 1800)
    if last_claim and (now - last_claim) < cd:
        return None
    tok_usd = _token_fee_usd(row, fees_usd)
    min_swap = float(g.get("claimMinSwapUsd") or 3.0)
    swap_tok = mode == "claim_swap" and tok_usd >= min_swap
    suffix = f" + swap shitcoin ~${tok_usd:.2f} → USDC" if swap_tok else ""
    reason = None
    if rule.get("claimMinUsd") and fees_usd >= rule["claimMinUsd"]:
        reason = f"auto claim: fee ${fees_usd:.2f} ≥ ${rule['claimMinUsd']:g}{suffix}"
    if not reason and rule.get("claimMaxTokenUsd") and tok_usd >= rule["claimMaxTokenUsd"]:
        reason = f"auto claim (anti-dump): fee shitcoin ${tok_usd:.2f} ≥ ${rule['claimMaxTokenUsd']:g}{suffix}"
    if not reason and rule.get("claimEveryHours") and fees_usd >= 3.0:
        ref_t = last_claim or float(rule.get("armedAt") or 0)
        if ref_t and (now - ref_t) >= float(rule["claimEveryHours"]) * 3600:
            reason = f"auto claim (jadwal {rule['claimEveryHours']:g}j): fee ${fees_usd:.2f}{suffix}"
    if not reason and rule.get("claimOnAbove") and row.get("state") == "above" and fees_usd >= 3.0:
        reason = f"auto claim (harga di atas range): panen fee ${fees_usd:.2f}{suffix}"
    if not reason:
        return None
    return {
        "action": "claim", "reason": reason, "patch": patch, "trigger": "claim",
        "swapToken": swap_tok, "feesUsd": round(fees_usd, 2), "tokenFeeUsd": round(tok_usd, 2),
    }


def decide(rule: dict, row: dict, g: dict, now: float) -> dict:
    """What to do for one armed rule and the row it belongs to. Returns action, reason, patch."""
    patch: dict = {"pnlPct": row.get("pnlPct"), "checkedAt": now, "state": row.get("state")}

    def out(action, reason, **extra):
        if action == "none" and rule.get("status") == "armed" and not g.get("paused"):
            cl = decide_claim(rule, row, g, now, patch)
            if cl is not None:
                return cl
        return {"action": action, "reason": reason, "patch": patch, **extra}

    if rule.get("status") != "armed":
        return out("none", "rule tidak aktif")
    if g.get("paused"):
        return out("none", "auto dijeda")
    pnl = row.get("pnlPct")
    if pnl is not None:
        prev_peak = rule.get("peakPnlPct")
        peak = pnl if prev_peak is None else max(float(prev_peak), pnl)
        patch["peakPnlPct"] = round(peak, 2)
    else:
        peak = rule.get("peakPnlPct")
    if rule.get("tp") and pnl is not None and pnl >= rule["tp"]:
        return out("exit", f"take profit: PnL {pnl:+.2f}% ≥ +{rule['tp']:g}%", trigger="tp")
    if rule.get("sl") and pnl is not None and pnl <= rule["sl"]:
        return out("exit", f"stop loss: PnL {pnl:+.2f}% ≤ {rule['sl']:g}%", trigger="sl")
    trail_drop = rule.get("trailDrop")
    if trail_drop and pnl is not None and peak is not None:
        trail_start = float(rule.get("trailStart") or 0.0)
        if peak >= trail_start:
            stop_at = peak - trail_drop
            patch["trailStopPct"] = round(stop_at, 2)
            if pnl <= stop_at:
                return out("exit", f"trailing stop: PnL {pnl:+.2f}% ≤ {stop_at:+.2f}% (peak {peak:+.2f}% − {trail_drop:g}%)", trigger="trail")
        else:
            patch["trailStopPct"] = None
    else:
        patch["trailStopPct"] = None
    be_at = rule.get("beAt")
    if be_at and pnl is not None and peak is not None and peak >= be_at and pnl <= 0.0:
        return out("exit", f"breakeven stop: PnL {pnl:+.2f}% ≤ 0% (pernah {peak:+.2f}% ≥ +{be_at:g}%)", trigger="be")
    side = row.get("state")
    flip = rule.get("flip") or "off"
    ask = row.get("kind") == "ask"
    if side not in ("above", "below"):
        patch.update(outSince=None, flipNotified=None, askOutSince=None)
        return out("none", "di dalam range")
    if ask and side == "below":
        # an ask rests below the price: waiting for it, not crossed. Report it once when it waits too long.
        patch["outSince"] = None
        since = rule.get("askOutSince")
        since = now if since is None else since
        patch["askOutSince"] = since
        hours = (now - since) / 3600
        if hours >= g["staleAskHours"] and not rule.get("staleNotified"):
            patch["staleNotified"] = True
            return out("notify", f"🧊 ask {hours:.0f} jam di atas harga tanpa fee: pertimbangkan Close+swap", trigger="stale")
        return out("none", f"ask: pegang token, nunggu harga naik masuk range ({hours:.1f} jam)")
    patch.update(askOutSince=None, staleNotified=None)
    if flip != "off" and ((not ask and side == "below") or (ask and side == "above")):
        want = "flip"
    elif ask:
        patch["outSince"] = None
        return out("none", "ask ketembus ke atas: flip mati, diam")
    else:
        want = _ALIAS.get(rule.get(side, "hold"), rule.get(side, "hold"))
    if want == "hold":
        patch["outSince"] = None
        return out("none", f"di luar range ({'atas' if side == 'above' else 'bawah'}), rule-nya diam")
    if want == "reentry" and side == "above":
        # as in DLMM Flip Terminal: only once the price holds a few % over the range's top, and not right
        # after a pump (the entry check of the pool now). The hold timer starts at the threshold.
        over = row.get("abovePct")
        if over is None:
            px = row.get("priceUsd") if row.get("priceUsd") is not None else row.get("price")
            rmax = row.get("rangeMax")
            if px is not None and rmax is not None and float(rmax) > 0:
                over = (float(px) - float(rmax)) / float(rmax) * 100.0
            elif row.get("mcapUsd") is not None and row.get("capHi") is not None and float(row["capHi"]) > 0:
                over = (float(row["mcapUsd"]) - float(row["capHi"])) / float(row["capHi"]) * 100.0
        need = float(g.get("reentryAbovePct") or 0)
        if over is not None and over < need:
            patch["outSince"] = None
            return out("none", f"harga {over:+.1f}% di atas range · re-entry di +{need:g}%")
        gates = row.get("entryGates") or []
        if g.get("respectEntryCheck", True) and gates:
            patch["outSince"] = None
            return out("none", "re-entry nunggu entry check lolos: " + "; ".join(str(x) for x in gates[:2]))
        if next_to_price(row):
            patch["outSince"] = None
            return out("none", "range sudah tepat di bawah harga, re-entry tidak mengubah apa-apa")
    since = rule.get("outSince") if rule.get("outSide") == side else None
    if since is None:
        since = now
    patch["outSince"], patch["outSide"] = since, side
    waited = now - since
    if waited < g["holdSec"]:
        return out("none", f"di luar range, nunggu {int(g['holdSec'] - waited)} dtk lagi")
    last = rule.get("lastFire") or 0
    if now - last < g["cooldownSec"]:
        return out("none", f"cooldown {int(g['cooldownSec'] - (now - last))} dtk")
    count = rule.get("dayCount", 0) if rule.get("day") == _day(now) else 0
    if count >= g["maxPerDay"]:
        return out("none", f"sudah {count}× hari ini (batas {g['maxPerDay']})")
    value = row.get("valueUsd")
    if value is None:
        return out("none", "nilai posisi tidak kebaca")
    if value > g["maxNotionalUsd"]:
        return out("none", f"nilai ${value:,.0f} di atas batas auto ${g['maxNotionalUsd']:,.0f}")
    where = "naik lewat atas range" if side == "above" else "turun lewat bawah range"
    if want == "flip":
        to = "bid" if ask else "ask"
        what = (f"harga {where}: flip ke ask (token dibuka lagi di atas harga, nggak dijual)" if to == "ask"
                else f"harga {where}: flip ke bid (quote dibuka lagi di bawah harga)")
        if flip == "alert":
            if rule.get("flipNotified"):
                return out("none", f"flip ke {to} siap: tekan tombol Flip")
            patch["flipNotified"] = True
            return out("notify", f"{what}. Mode alert: tekan Flip → {to} di Portfolio", trigger="flip", to=to)
        return out("flip", what, trigger="range", to=to)
    if want == "close":
        return out("exit", f"harga {where}: close + swap", trigger="range")
    return out("reentry", f"harga {where}: re-entry, range sama di harga sekarang", trigger="range")


class Store:
    """data/auto.json + data/auto_log.jsonl."""

    def __init__(self, directory: Path):
        self.dir = Path(directory)
        self._lock = threading.RLock()

    def _read(self) -> dict:
        try:
            d = json.loads((self.dir / FILE).read_text())
        except (OSError, ValueError):
            d = None
        if not isinstance(d, dict):
            d = {"rules": {}, "legacy": self._legacy()}
        d.setdefault("rules", {})
        d["global"] = clean_global({}, d.get("global"))
        return d

    def _legacy(self) -> dict:
        """Auto exits armed before positions were split were keyed by pool. Keep them to re-attach."""
        try:
            old = json.loads((self.dir / "auto_exit.json").read_text())
        except (OSError, ValueError):
            return {}
        return {p: {"pct": a.get("pct"), "symbol": a.get("symbol")} for p, a in old.items()
                if isinstance(a, dict) and a.get("status") == "armed" and a.get("pct")}

    def _write(self, d: dict) -> None:
        self.dir.mkdir(parents=True, exist_ok=True)
        path = self.dir / FILE
        tmp = path.with_suffix(".json.tmp")
        tmp.write_text(json.dumps(d, indent=1))
        tmp.replace(path)

    def view(self) -> dict:
        with self._lock:
            d = self._read()
            return {"global": d["global"], "rules": d["rules"]}

    def set_global(self, changes: dict) -> dict:
        with self._lock:
            d = self._read()
            d["global"] = clean_global(changes, d["global"])
            self._write(d)
            return d["global"]

    def set_rule(self, gid: str, body: dict, row: dict | None, now: float) -> dict | None:
        """Arm, change or (when everything is off) remove the rule of one position."""
        with self._lock:
            d = self._read()
            rule = clean_rule(body)
            if is_empty(rule):
                d["rules"].pop(gid, None)
                self._write(d)
                return None
            prev = d["rules"].get(gid) or {}
            keep = {k: prev[k] for k in ("lastFire", "day", "dayCount", "count", "peakPnlPct", "lastClaimAt", "claimCount") if k in prev}
            told = {side: v for side, v in (prev.get("alertTold") or {}).items() if v == rule.get(dict(ALERTS)[side])}
            if told:                                      # saved again with the same limit: not said twice
                keep["alertTold"] = told
            d["rules"][gid] = {**keep, **rule, "pool": (row or {}).get("pool") or prev.get("pool"),
                               "symbol": (row or {}).get("symbol") or prev.get("symbol"),
                               "armedAt": now, "status": "armed", "msg": "", "fails": 0}
            self._write(d)
            return d["rules"][gid]

    def patch(self, gid: str, patch: dict) -> dict | None:
        with self._lock:
            d = self._read()
            if gid not in d["rules"]:
                return None
            for k, v in patch.items():
                if v is None:
                    d["rules"][gid].pop(k, None)
                else:
                    d["rules"][gid][k] = v
            self._write(d)
            return d["rules"][gid]

    def move(self, old: str, new: str, patch: dict) -> None:
        """A re-entry burns the NFTs and mints new ones. The daily counts follow it, the caller turns the rule off."""
        with self._lock:
            d = self._read()
            rule = d["rules"].pop(old, None)
            if rule is None:
                rule = d["rules"].get(new)
            if rule is None:
                return
            rule.update({k: v for k, v in patch.items() if v is not None})
            for k in [k for k, v in patch.items() if v is None]:
                rule.pop(k, None)
            for k in ("outSince", "outSide", "askOutSince", "staleNotified", "peakPnlPct", "trailStopPct", "trouble", "hit", "goneAt",
                      "alertTold", "alertSeen", "alertTry"):
                rule.pop(k, None)
            d["rules"][new] = rule
            self._write(d)

    def turn_off(self, gid: str, msg: str = NEW_OFF) -> bool:
        """The position this rule was set on is gone and a new one took its place."""
        with self._lock:
            rule = self._read()["rules"].get(gid)
            if rule is None or rule.get("status") == "done":
                return False
            self.patch(gid, {"status": "done", "msg": msg, "fails": 0, **dict.fromkeys(
                ("pos", "trouble", "hit", "goneAt", "limitDay", "outSince", "outSide", "askOutSince", "staleNotified", "flipReady", "flipNotified", "peakPnlPct", "trailStopPct",
                 "alertTold", "alertSeen", "alertTry"))})
            return True

    def same_position(self, gid: str, rule: dict, row: dict, partial: bool, now: float) -> dict | None:
        """The rule with the positions it guards written down, or None when this row holds a new one."""
        ids, known = position_ids(row), rule.get("pos")
        new = set(ids) - set(known or [])
        if not ids or (known and not new):
            return rule
        growing = known and set(ids) & set(known) and now - float(rule.get("armedAt") or 0) < GROW_SEC
        if known and not growing:
            return None
        if partial:                                       # not all positions were read: write them down next time
            return rule
        with self._lock:
            if self._read()["rules"].get(gid) != rule:    # changed meanwhile: the next check decides
                return rule
            return self.patch(gid, {"pos": sorted(set(ids) | set(known or []))})

    def adopt_legacy(self, rows: list[dict], now: float) -> int:
        """Old per-pool take profits become one rule per position in that pool."""
        with self._lock:
            d = self._read()
            legacy = d.get("legacy") or {}
            if not legacy:
                return 0
            n = 0
            for r in rows:
                a = legacy.get(r["pool"])
                if a and r["id"] not in d["rules"]:
                    d["rules"][r["id"]] = {**clean_rule({"tp": a["pct"]}), "pool": r["pool"], "symbol": r.get("symbol"),
                                           "armedAt": now, "status": "armed", "msg": "", "fails": 0}
                    n += 1
            d["legacy"] = {}
            self._write(d)
            return n

    def recover(self, now: float) -> int:
        """Called once at start. A rule still "running" means the process died mid-action."""
        with self._lock:
            d = self._read()
            n = 0
            for rule in d["rules"].values():
                if rule.get("status") == "running":
                    rule.update(status="attention", msg="proses mati di tengah aksi. Cek wallet + explorer dulu, baru lanjutkan.")
                    n += 1
            if n:
                self._write(d)
            return n

    def log(self, event: dict) -> None:
        self.dir.mkdir(parents=True, exist_ok=True)
        with self._lock:
            with open(self.dir / LOG, "a") as f:
                f.write(json.dumps(event, default=str) + "\n")

    def log_tail(self, n: int = 20) -> list[dict]:
        try:
            lines = (self.dir / LOG).read_text().splitlines()
        except OSError:
            return []
        out = []
        for ln in lines[-n:]:
            try:
                out.append(json.loads(ln))
            except ValueError:
                continue
        return out


def worry(store: Store, gid: str, code: str, now: float, *, hit: bool = False, tried: bool = False,
          symbol=None, why: str = "", stopped: bool = False) -> None:
    """A stop could not watch (hit=False) or fired without closing (hit=True). Alerts once it lasts, then every half hour."""
    from . import notify
    with store._lock:
        rule = store.view()["rules"].get(gid)
        if rule is None or not has_stop(rule):
            return
        old = rule.get("trouble") or {}
        same = bool(old) and bool(old.get("hit")) == hit
        t = {"code": code, "hit": hit, "why": why[:160], "since": old["since"] if same else now, "at": now,
             "tries": int(old.get("tries") or 0) + 1 if same and tried else int(tried),
             "alertAt": old.get("alertAt") if same else None}
        if tried:
            t["next"] = now + min(300, RETRY_SEC * 2 ** max(0, t["tries"] - 3))
        lasted = now - t["since"]
        due = stopped or (lasted >= (HIT_ALERT_SEC if hit else BLIND_ALERT_SEC)
                          and now - float(t["alertAt"] or 0) >= ALERT_AGAIN_SEC)
        if due:
            t["alertAt"] = now
        store.patch(gid, {"trouble": t})
    name = symbol or rule.get("symbol") or gid
    if not same:
        store.log({"ts": now, "id": gid, "symbol": name, "kind": "trouble", "code": code, "hit": hit, "why": why[:160]})
    if due:
        notify.guard(store.dir.name, name, code, lasted / 60, hit, rule.get("pnlPct"), stopped)


def calm(store: Store, gid: str, now: float, say=None) -> None:
    """The stop can watch again. Says so only when the phone was told that it could not."""
    rule = store.view()["rules"].get(gid) or {}
    t = rule.get("trouble")
    if not t:
        return
    store.patch(gid, {"trouble": None})
    store.log({"ts": now, "id": gid, "symbol": rule.get("symbol"), "kind": "calm", "code": t.get("code")})
    if t.get("alertAt") and say:
        say(f"👌 Stop {rule.get('symbol') or gid} jaga lagi, datanya udah kebaca.")


def cannot_watch(store: Store, code: str, now: float, why: str = "") -> None:
    """The whole check failed: no portfolio, no wallet. Every armed stop is blind."""
    for gid, rule in store.view()["rules"].items():
        if rule.get("status") == "armed" and has_stop(rule):
            hit = bool((rule.get("trouble") or {}).get("hit"))
            worry(store, gid, code, now, hit=hit, why=why)


def _confirm(rule: dict, row: dict, d: dict, g: dict, now: float, reread) -> tuple[dict | None, dict, str]:
    """A second reading for a stop. Returns the decision to use (None = not confirmed yet), its row, and why not."""
    last = rule.get("hit") or {}
    pnl = row.get("pnlPct")
    before = last.get("trigger") == d.get("trigger") and 0 < now - float(last.get("at") or 0) <= READ_AGREE_SEC
    for attempt in range(2):
        try:
            fresh, partial = reread(row)
        except Exception:
            fresh, partial = None, True
        if fresh is None or partial or fresh.get("pnlPct") is None:
            # the check before this one read the same thing: that is the second reading
            return (d, row, "") if before else (None, row, "bacaan kedua belum dapat")
        again = decide(rule, fresh, g, now)
        if again.get("trigger") not in STOP_TRIGGERS:
            return again, fresh, "bacaan pertama nggak kebukti"
        if attempt or abs(float(fresh["pnlPct"]) - float(pnl)) <= JUMP_PCT:
            return again, fresh, ""
        pnl = fresh["pnlPct"]
    return None, row, ""


def tell_pnl(store: Store, rows: list[dict], now: float, say) -> list[dict]:
    """PnL alerts, after every stop had its turn: a slow phone service must not hold one up."""
    from . import notify
    view, by_id, done = store.view(), {r["id"]: r for r in rows}, []
    if view["global"].get("paused"):
        return done
    for gid, rule in view["rules"].items():
        row = by_id.get(gid)
        if rule.get("status") != "armed" or not row or row.get("pnlPct") is None or not any(rule.get(key) for _, key in ALERTS):
            continue
        pnl, told = float(row["pnlPct"]), rule.get("alertTold") or {}
        side = next((s for s, key in ALERTS if rule.get(key) and told.get(s) != rule[key]
                     and (pnl >= rule[key] if s == "up" else pnl <= rule[key])), None)
        if side is None or rule.get("alertSeen") != side:     # the first reading: one odd price stays quiet
            if rule.get("alertSeen") != side:
                store.patch(gid, {"alertSeen": side, "alertTry": None})
            continue
        tried = rule.get("alertTry") or {}
        if tried and now - float(tried.get("at") or 0) < ALERT_RETRY_SEC:
            continue
        limit, name = rule[dict(ALERTS)[side]], row.get("symbol") or gid
        worth = f", nilai ${row['valueUsd']:,.0f}" if isinstance(row.get("valueUsd"), (int, float)) else ""
        msg = f"PnL {pnl:+.1f}%, udah lewat batas {limit:+g}%{worth}. Cuma kabar, posisinya nggak ditutup."
        n = int(tried.get("n") or 0) + 1
        if say(f"🔔 {name}: {msg}") is False and notify.channels() and n < ALERT_TRIES:
            store.patch(gid, {"alertTry": {"n": n, "at": now}})
            continue
        with store._lock:
            if (store.view()["rules"].get(gid) or {}).get(dict(ALERTS)[side]) != limit:
                continue                                      # changed while it was being sent
            store.patch(gid, {"alertTold": {**told, side: limit}, "alertSeen": None, "alertTry": None})
        store.log({"ts": now, "id": gid, "symbol": name, "kind": "alert", "reason": msg})
        done.append({"id": gid, "ok": True, "action": "notify", "msg": msg})
    return done


def run_once(store, rows, partial, now, execute, say=None, reread=None):
    """reread(row) -> (the same position read again, partial). Without it one reading is enough (tests, simulations)."""
    from .execution import exclusive
    with exclusive(store.dir / "auto-tick.lock") as acquired:
        if not acquired:
            return []
        done = _run_once(store, rows, partial, now, execute, say, reread)
        return done + tell_pnl(store, rows, now, say or (lambda text: None))


def _run_once(store: Store, rows: list[dict], partial: bool, now: float, execute, say=None, reread=None) -> list[dict]:
    """Check every armed rule against the portfolio that was just read.

    execute(action, rule, row, decision) -> dict from the executor:
      ok        the action went through (or simulated fine)
      dryRun    nothing was sent
      sent      at least one transaction was sent before a failure
      newId     the group id of the position a re-entry opened
    """
    from . import notify
    say = say or (lambda text: None)
    view = store.view()
    g = view["global"]
    by_id = {r["id"]: r for r in rows}
    done = []
    for gid, rule in list(view["rules"].items()):
        if rule.get("status") != "armed":
            continue
        row = by_id.get(gid)
        if row is None:
            if partial:
                worry(store, gid, "position", now, hit=bool((rule.get("trouble") or {}).get("hit")))
            elif reread and has_stop(rule) and not rule.get("goneAt"):
                store.patch(gid, {"goneAt": now, "msg": "posisi nggak kebaca, dicek sekali lagi"})
            else:                                         # one empty answer of a node must not switch a stop off
                store.patch(gid, {"status": "done", "msg": "posisi sudah nggak ada", "checkedAt": now,
                                  "trouble": None, "hit": None, "goneAt": None})
            continue
        if rule.get("goneAt"):
            rule = store.patch(gid, {"goneAt": None})
        same = store.same_position(gid, rule, row, partial, now)
        if same is None:
            with store._lock:
                if store.view()["rules"].get(gid) != rule or not store.turn_off(gid):
                    continue
            store.log({"ts": now, "id": gid, "symbol": row.get("symbol"), "kind": "off", "reason": NEW_OFF})
            say(f"🔕 {row.get('symbol') or gid}: {NEW_OFF}")
            done.append({"id": gid, "ok": True, "action": "off", "msg": NEW_OFF})
            continue
        rule = same
        d = decide(rule, row, g, now)
        trouble, stop = rule.get("trouble") or {}, d.get("trigger") in STOP_TRIGGERS
        if stop and now < float(trouble.get("next") or 0) - 5:
            continue                                      # it just failed: a short pause before the next try
        peak, was = d["patch"].get("peakPnlPct"), rule.get("peakPnlPct")
        if reread and not stop and rule.get("trailDrop") and peak is not None and was is not None and peak - was > JUMP_PCT:
            # a jump that is not real would put the trailing stop far too high
            try:
                fresh, part = reread(row)
            except Exception:
                fresh, part = None, True
            seen = None if fresh is None or part else fresh.get("pnlPct")
            if seen is None or abs(seen - row["pnlPct"]) > JUMP_PCT:
                d["patch"].update(peakPnlPct=was, trailStopPct=rule.get("trailStopPct"))
        if stop and reread and not g.get("paused"):
            asked = d
            d, row, doubt = _confirm(rule, row, d, g, now, reread)
            if d is None:
                store.patch(gid, {"hit": {"trigger": asked["trigger"], "at": now}, "checkedAt": now, "pnlPct": row.get("pnlPct"),
                                  "msg": f"{asked['reason']}. Nunggu bacaan kedua."})
                worry(store, gid, "unconfirmed", now, hit=True, symbol=row.get("symbol"))
                continue
            stop = d.get("trigger") in STOP_TRIGGERS
            d["confirmed"] = stop
            if doubt:
                store.log({"ts": now, "id": gid, "symbol": row.get("symbol"), "kind": "doubt", "reason": asked["reason"],
                           "again": row.get("pnlPct")})
        if stop:
            d["patch"]["hit"] = {"trigger": d["trigger"], "at": now}
            d["attempt"] = int(trouble.get("tries") or 0) if trouble.get("hit") else 0
        else:
            d["patch"]["hit"] = None
        d["patch"]["msg"] = "" if d["action"] != "none" else d["reason"]
        with store._lock:
            if store.view()["rules"].get(gid) != rule:
                continue
            if d["action"] not in ("none", "notify"):
                d["patch"].update(status="running", msg=d["reason"])
            rule = store.patch(gid, d["patch"])
        if not stop and has_stop(rule):
            if row.get("pnlPct") is None:
                worry(store, gid, "price", now, symbol=row.get("symbol"))
            else:
                calm(store, gid, now, say)
        if d["action"] == "none":
            continue
        if d["action"] == "notify":
            store.patch(gid, {"msg": d["reason"], **({"flipReady": d.get("to")} if d.get("to") else {})})
            store.log({"ts": now, "id": gid, "symbol": row.get("symbol"), "kind": "alert", "reason": d["reason"]})
            say(f"🔔 {row.get('symbol') or gid}: {d['reason']}")
            done.append({"id": gid, "ok": True, "action": "notify", "msg": d["reason"]})
            continue
        sym = row.get("symbol") or gid
        if not d.get("attempt") and rule.get("limitDay") != _day(now):   # said once, not at every new try
            store.log({"ts": now, "id": gid, "symbol": sym, "kind": "fire", "action": d["action"], "reason": d["reason"]})
            say(f"🎯 AUTO {sym} ({gid}): {d['reason']}")
        try:
            res = execute(d["action"], rule, row, d) or {}
        except Exception as exc:                      # the executor bridge itself broke
            res = {"ok": False, "error": "Executor interrupted", "status": "confirmation_unknown"}
        if res.get("requiresAttention") or res.get("status") in ("partial", "confirmation_unknown"):
            res = {**res, "ok": False, "sent": True, "notReady": False}
        if res.get("locked") and res.get("sent") is False and not res.get("requiresAttention"):
            store.patch(gid, {"status": "armed", "msg": "Wallet sibuk, tunggu cek berikutnya"})
            if stop:
                worry(store, gid, "busy", now, hit=True, symbol=sym)
            done.append({"id": gid, "ok": False, "action": d["action"], "locked": True})
            continue
        if res.get("notReady") and not res.get("sent"):                             # on chain it is not crossed yet: wait, count nothing
            store.patch(gid, {"status": "armed", "msg": res.get("error") or "belum ketembus on-chain, nunggu", "outSince": None,
                              "limitDay": _day(now) if res.get("status") == "limit" else None})
            if stop:
                worry(store, gid, "refused", now, hit=True, tried=True, symbol=sym, why=str(res.get("error") or ""))
            continue
        if res.get("ok") and res.get("noop"):             # nothing to do, nothing sent, nothing counted
            if d["action"] == "claim":
                store.patch(gid, {"status": "armed", "msg": res.get("note") or "Belum ada fee untuk diklaim."})
                continue
            store.patch(gid, {"status": "armed", "msg": "range sudah tepat di samping harga, tidak ada yang diubah", "outSince": None})
            continue
        ok, dry = bool(res.get("ok")), bool(res.get("dryRun"))
        ranged = d.get("trigger") == "range"
        count = (rule.get("dayCount", 0) if rule.get("day") == _day(now) else 0) + (1 if ranged else 0)
        fired = {"lastFire": now, "day": _day(now), "dayCount": count}
        if not ok:
            err = f"{res.get('stage') or res.get('step') or ''} {res.get('error') or 'gagal'}".strip()[:240]
            fails = int(rule.get("fails") or 0) + 1
            if res.get("status") == "reverted" and res.get("requiresAttention") is False:
                patch = {"status": "failed", "msg": "Revert di chain. Auto berhenti agar gas tidak terpakai lagi."}
            elif res.get("sent") or res.get("retryable") is not True or res.get("sent") is not False:
                patch = {"status": "attention", "msg": f"berhenti di tengah: {err}. Token mungkin ada di wallet. Tidak diulang otomatis."}
                if res.get("saleQueued"):                 # only the sale is tried again, never the close
                    patch["msg"] = str(res.get("error"))[:240]
            elif stop:                                    # nothing was sent: a stop never gives up
                patch = {"status": "armed", "msg": f"belum nutup, sudah {fails}× nyoba: {err}"}
            elif fails >= MAX_FAILS:
                patch = {"status": "failed", "msg": f"gagal {fails}×: {err}"}
            else:
                patch = {"status": "armed", "msg": f"gagal ({fails}/{MAX_FAILS}), dicoba lagi setelah cooldown: {err}"}
            store.patch(gid, {**patch, "fails": fails, "lastFire": now})
            if stop and patch["status"] == "armed":
                worry(store, gid, "failed", now, hit=True, tried=True, symbol=sym, why=err)
            elif stop and patch["status"] == "failed":
                worry(store, gid, "reverted", now, hit=True, symbol=sym, stopped=True)
            store.log({"ts": now, "id": gid, "symbol": sym, "kind": "fail", "action": d["action"], "error": err,
                       "sent": bool(res.get("sent"))})
            if patch["status"] == "attention":
                notify.critical(store.dir.name, gid, {**res, "requiresAttention": True})
            elif not (stop and patch["status"] == "armed" and fails > 1):
                say(f"❌ AUTO {sym}: {'belum nutup, dicoba lagi' if stop and patch['status'] == 'armed' else patch['status']}")
            done.append({"id": gid, "ok": False, "action": d["action"], "msg": patch["msg"]})
            continue
        if d["action"] == "exit":
            msg = "simulasi close lolos (practice, tidak ada yang dikirim)" if dry else "closed + swapped"
            store.patch(gid, {**fired, "status": "done", "msg": msg, "fails": 0, "trouble": None, "hit": None})
        elif d["action"] == "claim":
            cn = int(rule.get("claimCount") or 0) + (0 if dry else 1)
            sw_txt = " + swap → USDC" if d.get("swapToken") else ""
            msg = f"simulasi claim{sw_txt} lolos (practice)" if dry else f"claimed ${d.get('feesUsd', 0):.2f}{sw_txt} (#{cn})"
            if not dry and res.get("note"):
                msg = res["note"] + (" Swap selesai." if res.get("swap") else "")
            store.patch(gid, {"status": "armed", "msg": msg, "fails": 0, "lastClaimAt": now, "claimCount": cn})
        elif dry:
            what = f"flip ke {d.get('to')}" if d["action"] == "flip" else "re-entry"
            msg = f"simulasi {what} lolos (practice, tidak ada yang dikirim)"
            store.patch(gid, {**fired, "status": "armed", "msg": msg, "fails": 0, "outSince": None})
        else:
            n = int(rule.get("count") or 0) + 1
            msg = f"flip ke {d.get('to')} #{n} selesai" if d["action"] == "flip" else f"re-entry #{n} selesai"
            msg = f"{msg}. {NEW_OFF}"
            patch = {**fired, "count": n}
            if not res.get("newId"):
                store.patch(gid, {**fired, "status":"attention","msg":"Verify new position"})
                notify.critical(store.dir.name, gid, {**res, "requiresAttention": True, "stage": "verify"})
                done.append({"id":gid, "ok":False, "requiresAttention":True})
                continue
            if res.get("newId") and res["newId"] != gid:
                store.move(gid, res["newId"], patch)
            else:
                store.patch(gid, patch)
            store.turn_off(res["newId"], msg)
        store.log({"ts": now, "id": gid, "symbol": sym, "kind": "simulated" if dry else "done", "action": d["action"],
                   "newId": res.get("newId"), "hash": res.get("hash")})
        say(f"✅ AUTO {sym}: {msg}")
        done.append({"id": gid, "ok": True, "action": d["action"], "msg": msg, "dryRun": dry})
    return done

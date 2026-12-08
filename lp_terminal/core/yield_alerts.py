"""Multi-chain High-Yield Pool Alert Tracker (>= 10%/day default) for Telegram + Web UI popup.

Evaluates scanned pools across all chains (Elysium, RH, Solana, BNB) in the background,
tracks per-pool cooldowns and spike escalations in `data/yield_alerts.json`, sends batched
Telegram alerts via `notify.send`, and exposes alert history for cross-chain Web UI popups.
"""
from __future__ import annotations

import json
import os
import threading
import time
from pathlib import Path
from typing import Callable

from . import chains, notify

MAX_HISTORY = 80

DEFAULT_CONFIG: dict = {
    "enabled": True,
    "telegram": True,
    "minFeePctDay": 10.0,
    "minTvlUsd": 5000.0,
    "cooldownMin": 60,
    "spikeMultiplier": 1.5,
    "requireGates": False,
    "skipClones": True,
    "chains": list(chains.CHAIN_ORDER),
}


def telegram_configured() -> bool:
    return bool(os.environ.get("TELEGRAM_BOT_TOKEN", "").strip() and os.environ.get("TELEGRAM_CHAT_ID", "").strip())


def _fee1h_pct(row: dict) -> float:
    fpd = row.get("feePctDay")
    if isinstance(fpd, dict):
        v = fpd.get("1h")
        if v is not None:
            try:
                return float(v)
            except (TypeError, ValueError):
                pass
    try:
        return float(row.get("feePace24h") or 0.0)
    except (TypeError, ValueError):
        return 0.0


def _fee24h_pct(row: dict) -> float | None:
    fpd = row.get("feePctDay")
    if isinstance(fpd, dict) and fpd.get("24h") is not None:
        try:
            return float(fpd["24h"])
        except (TypeError, ValueError):
            pass
    if row.get("feePace24h") is not None:
        try:
            return float(row["feePace24h"])
        except (TypeError, ValueError):
            return None
    return None


def _fmt_usd(val: float | None) -> str:
    if val is None:
        return "-"
    v = float(val)
    if v >= 1_000_000:
        return f"${v / 1_000_000:.2f}M"
    if v >= 1_000:
        return f"${v / 1_000:.1f}k"
    return f"${v:.0f}"


def format_telegram_batch(chain_id: str, alerts: list[dict], cfg: dict) -> str:
    meta = chains.get_chain(chain_id)
    thr = float(cfg.get("minFeePctDay") or 10.0)
    hdr = f"🔥 HIGH-YIELD LP [{meta['short']}] · {len(alerts)} pool ≥ {thr:g}%/hari"
    lines = [hdr]
    for a in alerts[:10]:
        tag = "⚡SPIKE" if a.get("reason") == "spike" else ("🔁" if a.get("reason") == "cooldown" else "🆕")
        f1 = f"{a['fee1hPct']:.1f}%/d"
        f24 = f" (24h {a['fee24hPct']:.1f}%)" if a.get("fee24hPct") is not None else ""
        chg = f" · 1h {a['priceChg1h']:+.1f}%" if a.get("priceChg1h") is not None else ""
        vd = a.get("verdict") or "-"
        lines.append(f"{tag} {a['symbol']} · {f1}{f24} · TVL {_fmt_usd(a.get('tvlUsd'))}{chg} · {vd}")
    if len(alerts) > 10:
        lines.append(f"… +{len(alerts) - 10} pool lagi di LP Terminal")
    return "\n".join(lines)


class YieldAlertStore:
    def __init__(self, data_dir: Path):
        self.path = Path(data_dir) / "yield_alerts.json"
        self._lock = threading.Lock()
        self._cfg: dict = dict(DEFAULT_CONFIG)
        self._seen: dict[str, dict] = {}
        self._history: list[dict] = []
        self._seq: int = 0
        self._load()

    def _load(self) -> None:
        if not self.path.is_file():
            return
        try:
            raw = json.loads(self.path.read_text(encoding="utf-8"))
            if isinstance(raw.get("config"), dict):
                self._cfg = self._sanitize_config({**DEFAULT_CONFIG, **raw["config"]})
            if isinstance(raw.get("seen"), dict):
                self._seen = raw["seen"]
            if isinstance(raw.get("history"), list):
                self._history = raw["history"][:MAX_HISTORY]
            self._seq = int(raw.get("seq") or max((int(x.get("id") or 0) for x in self._history), default=0))
        except (OSError, ValueError, TypeError):
            pass

    def _save_locked(self) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        payload = {
            "config": self._cfg,
            "seen": self._seen,
            "history": self._history[:MAX_HISTORY],
            "seq": self._seq,
        }
        tmp = self.path.with_suffix(".json.tmp")
        tmp.write_text(json.dumps(payload, indent=2, default=str), encoding="utf-8")
        tmp.replace(self.path)

    @staticmethod
    def _sanitize_config(raw: dict) -> dict:
        out = dict(DEFAULT_CONFIG)
        out["enabled"] = bool(raw.get("enabled", True))
        out["telegram"] = bool(raw.get("telegram", True))
        out["requireGates"] = bool(raw.get("requireGates", False))
        out["skipClones"] = bool(raw.get("skipClones", True))
        for key, lo, hi, default in (
            ("minFeePctDay", 0.5, 500.0, 10.0),
            ("minTvlUsd", 0.0, 1e9, 5000.0),
            ("spikeMultiplier", 1.1, 10.0, 1.5),
        ):
            try:
                v = float(raw.get(key, default))
                out[key] = max(lo, min(hi, v))
            except (TypeError, ValueError):
                out[key] = default
        try:
            out["cooldownMin"] = max(1, min(1440, int(float(raw.get("cooldownMin", 60)))))
        except (TypeError, ValueError):
            out["cooldownMin"] = 60
        raw_chains = raw.get("chains")
        if isinstance(raw_chains, list) and raw_chains:
            valid = [c for c in raw_chains if c in chains.CHAINS]
            out["chains"] = valid or list(chains.CHAIN_ORDER)
        else:
            out["chains"] = list(chains.CHAIN_ORDER)
        return out

    def update_config(self, changes: dict) -> dict:
        with self._lock:
            self._cfg = self._sanitize_config({**self._cfg, **(changes or {})})
            self._save_locked()
            return dict(self._cfg)

    def clear(self) -> int:
        with self._lock:
            n = len(self._history)
            self._history.clear()
            self._seen.clear()
            self._save_locked()
            return n

    def status(self, since_id: int = 0) -> dict:
        with self._lock:
            unseen = [x for x in self._history if int(x.get("id") or 0) > since_id]
            return {
                "ok": True,
                "config": dict(self._cfg),
                "telegramConfigured": telegram_configured(),
                "latestId": self._seq,
                "unseenCount": len(unseen),
                "unseen": unseen,
                "history": list(self._history[:50]),
            }

    def evaluate(
        self,
        chain_id: str,
        rows: list[dict],
        *,
        now: float | None = None,
        send_fn: Callable[[str], bool] | None = None,
    ) -> list[dict]:
        """Check scanned rows for a chain against yield threshold, send Telegram batch, persist history."""
        ts = float(now if now is not None else time.time())
        cid = chains.get_chain(chain_id)["id"]
        meta = chains.get_chain(cid)
        sender = send_fn or notify.send

        with self._lock:
            cfg = dict(self._cfg)
            if not cfg.get("enabled") or cid not in (cfg.get("chains") or chains.CHAIN_ORDER):
                return []

            min_fee = float(cfg.get("minFeePctDay") or 10.0)
            min_tvl = float(cfg.get("minTvlUsd") or 0.0)
            cooldown_s = int(cfg.get("cooldownMin") or 60) * 60
            spike_mult = float(cfg.get("spikeMultiplier") or 1.5)
            req_gates = bool(cfg.get("requireGates"))
            skip_clones = bool(cfg.get("skipClones", True))

            # Pick best pool per symbol on this chain to avoid duplicate alerts on same token
            cands: list[tuple[float, dict]] = []
            for r in rows or []:
                pool = str(r.get("pool") or "").strip()
                if not pool:
                    continue
                if skip_clones and r.get("clone"):
                    continue
                verdict = (r.get("verdict") or {}).get("level")
                if req_gates and verdict not in ("OPEN", "CAREFUL"):
                    continue
                tvl = float(r.get("tvlUsd") or 0.0)
                if tvl < min_tvl:
                    continue
                f1 = _fee1h_pct(r)
                if f1 < min_fee:
                    continue
                cands.append((f1, r))

            cands.sort(key=lambda x: x[0], reverse=True)
            picked: list[tuple[float, dict]] = []
            seen_syms: set[str] = set()
            for f1, r in cands:
                sym = str(r.get("symbol") or r.get("pool") or "?").upper()
                if sym in seen_syms:
                    continue
                seen_syms.add(sym)
                picked.append((f1, r))

            fired: list[dict] = []
            for f1, r in picked:
                pool = str(r.get("pool") or "").strip()
                key = f"{cid}:{pool.lower()}"
                prev = self._seen.get(key)
                reason = None
                if prev is None:
                    reason = "new"
                elif (ts - float(prev.get("ts") or 0.0)) >= cooldown_s:
                    reason = "cooldown"
                elif f1 >= float(prev.get("fee1hPct") or 0.0) * spike_mult:
                    reason = "spike"
                if reason is None:
                    continue

                self._seq += 1
                f24 = _fee24h_pct(r)
                chg1h = r.get("priceChg1h")
                try:
                    chg1h = round(float(chg1h), 1) if chg1h is not None else None
                except (TypeError, ValueError):
                    chg1h = None
                entry = {
                    "id": self._seq,
                    "ts": ts,
                    "chain": cid,
                    "chainShort": meta["short"],
                    "symbol": str(r.get("symbol") or pool[:8]),
                    "pool": pool,
                    "fee1hPct": round(f1, 2),
                    "fee24hPct": round(f24, 2) if f24 is not None else None,
                    "fees1hUsd": round(float((r.get("fees") or {}).get("1h") or 0.0), 2),
                    "tvlUsd": round(float(r.get("tvlUsd") or 0.0), 2),
                    "mcapUsd": round(float(r.get("mcapUsd") or 0.0), 2) if r.get("mcapUsd") is not None else None,
                    "vol24hUsd": round(float((r.get("vol") or {}).get("24h") or 0.0), 2),
                    "priceChg1h": chg1h,
                    "verdict": (r.get("verdict") or {}).get("level") or "-",
                    "reason": reason,
                    "tgSent": False,
                }
                self._seen[key] = {"ts": ts, "fee1hPct": round(f1, 2), "symbol": entry["symbol"]}
                fired.append(entry)

            if not fired:
                return []

            # Prepend to history (newest first)
            self._history = (fired + self._history)[:MAX_HISTORY]
            self._save_locked()

        # Send Telegram outside lock so network I/O never stalls HTTP requests
        tg_ok = False
        if cfg.get("telegram"):
            msg = format_telegram_batch(cid, fired, cfg)
            try:
                tg_ok = bool(sender(msg))
            except Exception:
                tg_ok = False
            if tg_ok:
                with self._lock:
                    ids = {x["id"] for x in fired}
                    for item in self._history:
                        if item["id"] in ids:
                            item["tgSent"] = True
                    for item in fired:
                        item["tgSent"] = True
                    self._save_locked()
        return fired

    def test_alert(self, *, send_fn: Callable[[str], bool] | None = None) -> dict:
        """Emit a test alert to both Telegram and Web UI history/popup."""
        sender = send_fn or notify.send
        now = time.time()
        with self._lock:
            cfg = dict(self._cfg)
            self._seq += 1
            entry = {
                "id": self._seq,
                "ts": now,
                "chain": "solana",
                "chainShort": "TEST",
                "symbol": "TEST-LP",
                "pool": "test-alert",
                "fee1hPct": float(cfg.get("minFeePctDay") or 10.0) + 2.5,
                "fee24hPct": float(cfg.get("minFeePctDay") or 10.0),
                "fees1hUsd": 125.0,
                "tvlUsd": 25000.0,
                "mcapUsd": 1200000.0,
                "vol24hUsd": 180000.0,
                "priceChg1h": 1.2,
                "verdict": "OPEN",
                "reason": "test",
                "tgSent": False,
            }
            self._history = ([entry] + self._history)[:MAX_HISTORY]
            self._save_locked()

        tg_ok = False
        if cfg.get("telegram"):
            txt = (
                f"🔥 TEST HIGH-YIELD LP ALERT\n"
                f"Tracker aktif: ≥ {cfg['minFeePctDay']:g}%/hari · TVL ≥ {_fmt_usd(cfg['minTvlUsd'])} · "
                f"Cooldown {cfg['cooldownMin']}m · Chains: {', '.join(cfg['chains'])}"
            )
            try:
                tg_ok = bool(sender(txt))
            except Exception:
                tg_ok = False
            if tg_ok:
                with self._lock:
                    entry["tgSent"] = True
                    self._save_locked()
        return {
            "ok": True,
            "alert": entry,
            "telegramSent": tg_ok,
            "telegramConfigured": telegram_configured(),
        }

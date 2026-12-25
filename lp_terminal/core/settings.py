"""Unified per-chain Settings overlay on top of config.json (data/<chain>/settings.json)."""
from __future__ import annotations

import copy
import json
from pathlib import Path

SCHEMA = [
    ("position.defaultSizeUsd", "Ladder", "Size default ($)", "num", {"min": 1}),
    ("position.ladderSlices", "Ladder", "Jumlah slice", "int", {"min": 1, "max": 100}),
    ("position.rangeTopPct", "Ladder", "Mulai dari (% di bawah harga, 0 = nempel)", "num", {"min": 0, "max": 98}),
    ("position.rangeBottomPct", "Ladder", "Range bottom (%, negatif)", "num", {"min": -99, "max": -1}),
    ("position.minRangePct", "Ladder", "Minta konfirmasi kalau range lebih sempit dari (%) (kosong = off)", "numnull", {"min": 0, "max": 98}),
    ("position.bankrollUsd", "Risk", "Bankroll LP ($)", "num", {"min": 1}),
    ("position.lossBudgetPct", "Risk", "Loss budget per posisi (% bankroll)", "num", {"min": 0.1, "max": 100}),
    ("trade.slippagePct", "Swap", "Slippage (%) dari quote (KyberSwap / Jupiter / Uniswap)", "num", {"min": 0.05, "max": 50}),
    ("trade.swapVia", "Swap", "Rute jual: auto · kyber/jupiter · pool", "select", {"options": ["auto", "kyber", "pool"]}),
    ("trade.maxBelowMarketPct", "Swap", "Tolak quote di bawah harga pool > (%)", "num", {"min": 1, "max": 95}),
    ("trade.maxLossPct", "Swap", "Jual lewat pool: max loss (%)", "num", {"min": 0.5, "max": 50}),
    ("filterPreset", "Gate", "Preset filter: balanced · strict (DLMM)", "select", {"options": ["balanced", "strict"]}),
    ("universe.quotes", "Gate", "Quote pool", "select", {"options": ["USDC", "USDG", "USDC+HYPE", "USDG+ETH", "USDC+SOL"]}),
    ("universe.minLpFeePct", "Gate", "Fee LP min (%)", "num", {"min": 0}),
    ("universe.maxLpFeePct", "Gate", "Fee LP maks (%)", "num", {"min": 0.01, "max": 100}),
    ("gates.minPoolAgeMinutes", "Gate", "Umur pool min (menit)", "num", {"min": 0}),
    ("gates.minTvlUsd", "Gate", "TVL min ($)", "num", {"min": 0}),
    ("gates.minMcapUsd", "Gate", "Mcap min ($) (kosong = off)", "numnull", {"min": 0}),
    ("gates.minFeePctDay", "Gate", "Fee 24h / TVL min (%/hari; 2.74 = APR 1000%)", "numnull", {"min": 0}),
    ("gates.maxPriceChg1hPct", "Gate", "Harga naik 1 jam maks (%) → WAIT", "numnull", {}),
    ("flags.pump1hPct", "Flag", "Pump 1h ≥ (%)", "numnull", {}),
    ("flags.drop6hPct", "Flag", "Drop 6h ≤ (%)", "numnull", {}),
    ("flags.minTvlUsd", "Flag", "TVL tipis < ($)", "numnull", {"min": 0}),
    ("flags.sellsShare1hPct", "Flag", "Seller ≥ (% trade 1 jam)", "numnull", {"min": 0, "max": 100}),
    ("flags.youngPoolHours", "Flag", "Pool muda < (jam)", "numnull", {"min": 0}),
    ("flags.volMcapBand.0", "Flag", "Vol 24h / mcap normal dari (x)", "num", {"min": 0}),
    ("flags.volMcapBand.1", "Flag", "Vol 24h / mcap normal sampai (x)", "num", {"min": 0}),
    ("flags.hookPool", "Flag", "Tandai pool ber-hook", "bool", {}),
    ("flags.cloneSymbol", "Flag", "Tandai token kloningan", "bool", {}),
    ("ping.top", "PING", "Top N", "int", {"min": 1, "max": 50}),
    ("ping.sortBy", "PING", "Urut berdasarkan", "select", {"options": ["volMcapFit", "fee1hPct", "fees1hUsd", "volTvl1h", "fee24hPct"]}),
    ("ping.mode", "PING", "Telegram: new / blast", "select", {"options": ["new", "blast"]}),
    ("ping.blastEveryMin", "PING", "Blast tiap (menit)", "int", {"min": 5, "max": 720}),
    ("ping.minVol24hUsd", "PING", "Volume 24h min ($)", "numnull", {"min": 0}),
    ("ping.minTvlUsd", "PING", "TVL min ($)", "numnull", {"min": 0}),
    ("ping.minMcapUsd", "PING", "Mcap min ($)", "numnull", {"min": 0}),
    ("ping.maxMcapUsd", "PING", "Mcap maks ($)", "numnull", {"min": 0}),
    ("ping.minPoolAgeHours", "PING", "Umur pool min (jam)", "numnull", {"min": 0}),
    ("ping.maxPoolAgeHours", "PING", "Umur pool maks (jam)", "numnull", {"min": 0}),
    ("ping.minFees1hUsd", "PING", "Fee 1 jam min ($)", "numnull", {"min": 0}),
    ("ping.minFeePctDay", "PING", "Fee/hari min (%)", "numnull", {"min": 0}),
    ("ping.requireGates", "PING", "Wajib lolos gate", "bool", {}),
    ("ping.skipClones", "PING", "Buang token kloningan dari PING", "bool", {}),
    ("web.refreshMin", "Web", "Refresh pool + portfolio tiap (menit)", "int", {"min": 1, "max": 120}),
    ("web.autoExitCheckMin", "Web", "Cek rule auto tiap (menit)", "int", {"min": 1, "max": 60}),
]
KEYS = {p: (kind, extra) for p, _, _, kind, extra in SCHEMA}

PRESETS = {
    "strict": {
        "gates.minFeePctDay": 2.74, "gates.maxPriceChg1hPct": 5, "gates.minPoolAgeMinutes": 60,
        "flags.youngPoolHours": 6, "flags.volMcapBand.0": 0.3, "flags.volMcapBand.1": 3,
        "flags.pump1hPct": 25, "flags.drop6hPct": -17, "flags.minTvlUsd": 25000,
        "ping.sortBy": "volMcapFit", "ping.minMcapUsd": 400000, "ping.maxMcapUsd": 10000000,
        "ping.maxPoolAgeHours": 250, "ping.minVol24hUsd": 50000, "ping.top": 10,
    },
}


def deep_merge(base: dict, over: dict) -> dict:
    out = copy.deepcopy(base)
    for k, v in (over or {}).items():
        if isinstance(v, dict) and isinstance(out.get(k), dict):
            out[k] = deep_merge(out[k], v)
        else:
            out[k] = copy.deepcopy(v)
    return out


def get_path(cfg: dict, path: str):
    cur = cfg
    for k in path.split("."):
        try:
            cur = cur[int(k) if k.isdigit() else k]
        except (KeyError, IndexError, TypeError):
            return None
    return cur


def set_path(cfg: dict, path: str, value) -> None:
    parts = path.split(".")
    cur = cfg
    for k, nxt in zip(parts[:-1], parts[1:]):
        if isinstance(cur, list):
            cur = cur[int(k)]
            continue
        if not isinstance(cur.get(k), (dict, list)):
            cur[k] = [None, None] if nxt.isdigit() else {}
        cur = cur[k]
    last = parts[-1]
    if isinstance(cur, list):
        cur[int(last)] = value
    else:
        cur[last] = value


def load_overlay(path: Path) -> dict:
    try:
        d = json.loads(path.read_text())
        return {k: v for k, v in d.items() if k in KEYS}
    except (OSError, ValueError):
        return {}


def apply(cfg: dict, overlay: dict | None = None) -> dict:
    ov = overlay or {}
    preset = ov.get("filterPreset", cfg.get("filterPreset"))
    for path, v in PRESETS.get(preset, {}).items():
        set_path(cfg, path, v)
    for path, v in ov.items():
        if path in KEYS:
            set_path(cfg, path, v)
    return cfg


def clean(path: str, raw):
    kind, ex = KEYS[path]
    if kind == "bool":
        return bool(raw)
    if kind == "select":
        if raw not in ex["options"]:
            raise ValueError(f"{path}: pilih salah satu {ex['options']}")
        return raw
    if raw in (None, ""):
        if kind == "numnull":
            return None
        raise ValueError(f"{path}: wajib diisi")
    try:
        v = float(raw)
    except (TypeError, ValueError):
        raise ValueError(f"{path}: {raw!r} bukan angka") from None
    if kind == "int":
        v = int(round(v))
    if "min" in ex and v < ex["min"] or "max" in ex and v > ex["max"]:
        raise ValueError(f"{path}: {v} di luar {ex.get('min', '-∞')}..{ex.get('max', '∞')}")
    return v


def save_overlay(path: Path, base_cfg: dict, changes: dict) -> dict:
    overlay = load_overlay(path)
    for k in changes:
        if k not in KEYS:
            raise ValueError(f"{k}: tidak bisa diubah")
    if "filterPreset" in changes:
        v = clean("filterPreset", changes["filterPreset"])
        if v == base_cfg.get("filterPreset"):
            overlay.pop("filterPreset", None)
        else:
            overlay["filterPreset"] = v
    ref = apply(copy.deepcopy(base_cfg), {"filterPreset": overlay.get("filterPreset", base_cfg.get("filterPreset"))})
    for k, raw in changes.items():
        if k == "filterPreset":
            continue
        v = clean(k, raw)
        if v == get_path(ref, k):
            overlay.pop(k, None)
        else:
            overlay[k] = v
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(overlay, indent=1))
    return overlay


def form(cfg: dict, base_cfg: dict) -> list[dict]:
    return [{"path": p, "group": g, "label": lab, "kind": kind, **extra,
             "value": get_path(cfg, p), "base": get_path(base_cfg, p)} for p, g, lab, kind, extra in SCHEMA]

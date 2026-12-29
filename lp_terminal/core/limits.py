"""Total limits the owner sets for every chain together: money in positions, and loss per day. Zero means off.

They stop a new position or a re-entry, by hand and by rule. A close is never stopped. No other code changes them.
"""
from __future__ import annotations

import json
from pathlib import Path

from . import execution

KEYS = ("maxDeployedUsd", "maxLossDayUsd")
CAP = 10_000_000.0


def load(data) -> dict:
    try:
        got = json.loads((Path(data) / "limits.json").read_text())
    except (OSError, ValueError):
        got = {}
    return clean(got if isinstance(got, dict) else {})


def clean(body: dict) -> dict:
    out = {}
    for k in KEYS:
        try:
            v = float(body.get(k) or 0)
        except (TypeError, ValueError):
            raise ValueError("Batas harus angka dolar, 0 artinya mati.") from None
        if not 0 <= v <= CAP:
            raise ValueError("Batas harus di antara 0 dan 10 juta dolar.")
        out[k] = round(v, 2)
    return out


def save(data, body: dict) -> dict:
    new = clean({**load(data), **{k: body[k] for k in KEYS if k in body}})
    Path(data).mkdir(parents=True, exist_ok=True)
    execution.write(Path(data) / "limits.json", new)
    return new


def refusal(limits: dict, action: str, params: dict, deployed: float, today: float) -> dict | None:
    """None lets the trade go on. deployed: value of every open position. today: net result of what ended today."""
    if action not in ("open", "tight-open", "reenter", "flip"):
        return None
    loss, cap = limits.get("maxLossDayUsd") or 0, limits.get("maxDeployedUsd") or 0
    text = None
    if loss and -today >= loss:
        text = f"Rugi hari ini ${-today:,.2f}, sudah nyentuh batas harian lo ${loss:,.0f}. Nutup posisi tetap bisa. Ubah batasnya di Catatan."
    elif cap and action in ("open", "tight-open"):
        try:
            usd = max(0.0, float(params.get("usd") or 0))
        except (TypeError, ValueError):
            usd = 0.0
        if deployed + usd > cap:
            text = f"Total modal jadi ${deployed + usd:,.0f}, lewat batas lo ${cap:,.0f}. Sisa jatah ${max(0.0, cap - deployed):,.0f}. Ubah batasnya di Catatan."
    return dict(ok=False, sent=False, retryable=True, notReady=True, status="limit", stage="limit", error=text) if text else None

"""A ladder much shallower than usual is only opened when the person confirmed that exact range.

The browser asks in the last confirmation, and the server checks again, so a page loaded before this
rule existed cannot skip it. Tight positions are narrow on purpose and use their own action.
"""
from __future__ import annotations

import math


def _num(v) -> float | None:
    try:
        v = float(v)
    except (TypeError, ValueError):
        return None
    return v if math.isfinite(v) else None


def limit(pos: dict) -> float:
    """The smallest depth opened without asking: the setting, but never more than the configured ladder itself."""
    least = _num(pos.get("minRangePct"))
    usual = abs(_num(pos.get("rangeBottomPct")) or 60.0) - abs(_num(pos.get("rangeTopPct")) or 0.0)
    return min(least, usual) if least and least > 0 else 0.0


def refusal(body: dict, pos: dict) -> str | None:
    """Why this open must not run yet, or None. `narrowOk` holds the bottom the person confirmed."""
    bottom = abs(_num(body.get("bottom")) or _num(pos.get("rangeBottomPct")) or 60.0)
    top = abs(_num(body.get("top") if body.get("top") not in (None, "") else pos.get("rangeTopPct")) or 0.0)
    if bottom - top >= limit(pos) - 1e-9:
        return None
    seen = _num(body.get("narrowOk"))
    if seen is not None and abs(seen - bottom) < 1e-6:
        return None
    return (f"Range cuma −{top:g}% sampai −{bottom:g}%, jauh lebih sempit dari biasanya. Belum ada yang dikirim. "
            "Muat ulang halaman, cek kolom bottom, lalu centang konfirmasi range sempit kalau memang sengaja.")

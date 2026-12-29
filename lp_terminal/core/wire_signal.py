"""The market mood of The Wire (the news desk on this Mac), shown in the open form. Information only: it blocks nothing."""
from __future__ import annotations

import json
import os
import threading
import time
import urllib.request

URL = "http://127.0.0.1:8800/api/wire"
KEEP, RETRY = 300, 60
_lock = threading.Lock()
_kept: dict = {"t": 0.0, "wait": 0, "data": None}


def trim(raw: dict, now: float) -> dict | None:
    """Only the few fields the form shows. None when the desk has nothing to say yet."""
    hub = raw.get("hub") if isinstance(raw.get("hub"), dict) else {}
    view = hub.get("stance") if isinstance(hub.get("stance"), dict) else {}
    market = raw.get("market") if isinstance(raw.get("market"), dict) else {}
    sectors = [{"name": str(s.get("name"))[:40], "pct": round(float(s["change_24h_pct"]), 1)} for s in market.get("sectors") or []
               if isinstance(s, dict) and isinstance(s.get("change_24h_pct"), (int, float))]
    key = str(view.get("key") or "unknown")
    if key == "unknown" and not sectors:
        return None
    made = raw.get("generated_at")
    return {"key": key, "label": str(view.get("label") or "")[:40], "headline": str(view.get("headline") or "")[:200],
            "best": sectors[:2], "worst": sectors[2:][-2:], "ageMin": max(0, int((now - made) / 60)) if isinstance(made, (int, float)) else None}


def read(now: float | None = None, fetch=None) -> dict:
    now = time.time() if now is None else now
    with _lock:
        if now - _kept["t"] < _kept["wait"]:
            return {"ok": True, "signal": _kept["data"]}
        try:
            data = trim((fetch or _fetch)(), now)
        except Exception:                                    # The Wire is not running: the form just leaves it out
            data = None
        _kept.update(t=now, data=data, wait=KEEP if data else RETRY)
        return {"ok": True, "signal": data}


def _fetch() -> dict:
    with urllib.request.urlopen(os.environ.get("LP_WIRE_URL") or URL, timeout=2.5) as resp:
        return json.loads(resp.read(8_000_000))

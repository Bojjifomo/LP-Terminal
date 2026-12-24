"""Why something failed today, kept in memory so AGY Office can put it in the daily error backlog.

Trade results stay generic on purpose ("outcome unknown"). This keeps the real cause beside them.
Recording never raises and never changes a result. Secrets, link paths and full wallets are removed.
"""
from __future__ import annotations

import re
import threading
import time
import traceback
from collections import OrderedDict
from datetime import datetime
from pathlib import Path

KEEP = 40
_lock = threading.Lock()
_rows: "OrderedDict[str, dict]" = OrderedDict()

_URL = re.compile(r"(\w+://)(?:[^\s/@'\"]*@)?([^\s/:?#'\")]+)[^\s'\")]*")
_SECRET = re.compile(r"((?:api[-_]?key|key|token|secret|password|pin|authorization|bearer)\"?\s*[=:\s]\s*\"?)[^\s\",&]+", re.I)
_BYTES = re.compile(r"\[\s*(?:\d{1,3}\s*,\s*){31,}\d{1,3}\s*\]")
_LONG = re.compile(r"\b(?:0x)?[A-Za-z0-9]{32,}\b")


def scrub(text: object, limit: int = 300) -> str:
    s = " ".join(str(text)[:4000].split())
    s = _BYTES.sub("[hidden]", s)
    s = _URL.sub(r"\1\2", s)
    s = _SECRET.sub(r"\1[hidden]", s)
    return _LONG.sub(lambda m: m.group()[:6] + "…", s)[:limit]


def _where(exc: BaseException) -> str:
    """Deepest frame inside this repo, e.g. engines.py:813 in execute_solana."""
    root = str(Path(__file__).resolve().parents[2])
    frames = traceback.extract_tb(exc.__traceback__)
    own = [f for f in frames if f.filename.startswith(root)] or list(frames)
    return f"{Path(own[-1].filename).name}:{own[-1].lineno} in {own[-1].name}" if own else ""


def record(source: str, cause: object, *, chain: str | None = None, **facts: object) -> None:
    """Repeats of the same problem only raise its count."""
    try:
        is_exc = isinstance(cause, BaseException)
        row = {
            "source": str(source)[:80], "chain": chain,
            "message": scrub(f"{type(cause).__name__}: {cause}" if is_exc else cause),
            "where": _where(cause) if is_exc else None,
            **{k: scrub(v, 120) for k, v in facts.items() if v not in (None, "")},
        }
        key = f"{row['source']}|{chain}|{re.sub(r'[0-9]+', '#', row['message'])}|{row['where']}"
        now = time.time()
        with _lock:
            old = _rows.pop(key, None)
            _rows[key] = {**row, "first": old["first"] if old else now, "ts": now, "count": old["count"] + 1 if old else 1}
            while len(_rows) > KEEP:
                _rows.popitem(last=False)
    except Exception:
        pass


def recent() -> list[dict]:
    """Today's problems, newest first."""
    today = datetime.now().date()
    with _lock:
        for key in [k for k, r in _rows.items() if datetime.fromtimestamp(r["ts"]).date() != today]:
            del _rows[key]
        return [dict(r) for r in reversed(_rows.values())]


def clear() -> None:
    with _lock:
        _rows.clear()

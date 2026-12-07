"""Live multi-chain activity feed (persisted to data/activity_log.jsonl)."""
from __future__ import annotations

import json
import threading
import time
from pathlib import Path

KEEP = 60
_lock = threading.Lock()
_items: list[dict] = []
_seq = 0
_path: Path | None = None


def init(data_dir: Path) -> None:
    global _path, _seq
    with _lock:
        _path = Path(data_dir) / "activity_log.jsonl"
        _items.clear()
        if _path.is_file():
            for ln in _path.read_text().splitlines()[-KEEP:]:
                try:
                    it = json.loads(ln)
                    if it.get("status") == "running":
                        it["status"] = "failed"
                        it.setdefault("result", {})["error"] = "server restarted mid-action"
                    _items.append(it)
                    _seq = max(_seq, int(it.get("id") or 0))
                except Exception:
                    continue


def _save() -> None:
    if _path is None:
        return
    _path.parent.mkdir(parents=True, exist_ok=True)
    tmp = _path.with_suffix(".jsonl.tmp")
    tmp.write_text("\n".join(json.dumps(x, default=str) for x in _items[-KEEP:]) + ("\n" if _items else ""))
    tmp.replace(_path)


def start(chain: str, kind: str, title: str, *, symbol: str | None = None, auto_: bool = False, practice: bool = False) -> int:
    global _seq
    with _lock:
        _seq += 1
        it = {
            "id": _seq, "chain": chain, "kind": kind, "title": title, "symbol": symbol,
            "auto": auto_, "practice": practice, "status": "running",
            "startedAt": time.time(), "endedAt": None, "steps": [], "result": None,
        }
        _items.append(it)
        if len(_items) > KEEP:
            del _items[:-KEEP]
        _save()
        return _seq


def step(aid: int, msg: str, *, hash_: str | None = None, ok: bool | None = None) -> None:
    with _lock:
        for it in reversed(_items):
            if it["id"] == aid:
                it["steps"].append({"ts": time.time(), "msg": str(msg)[:240], "hash": hash_, "ok": ok})
                break


def finish(aid: int, status: str, result: dict | None = None) -> None:
    with _lock:
        for it in reversed(_items):
            if it["id"] == aid:
                it["status"] = status
                it["endedAt"] = time.time()
                it["result"] = result or {}
                break
        _save()


def clear() -> int:
    with _lock:
        before = len(_items)
        _items[:] = [x for x in _items if x.get("status") == "running"]
        _save()
        return before - len(_items)


def recent(chain: str | None = None, limit: int = 30) -> dict:
    with _lock:
        rows = [x for x in reversed(_items) if not chain or chain == "all" or x.get("chain") == chain]
        running = sum(1 for x in rows if x.get("status") == "running")
        return {"items": rows[:limit], "running": running}

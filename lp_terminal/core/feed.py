"""Live multi-chain activity feed (persisted to data/activity_log.jsonl)."""
from __future__ import annotations

import json
import threading
import time
from pathlib import Path

KEEP = 60
_lock = threading.Lock()
_items: list[dict] = []
_tasks: dict[str, dict] = {}
_seq = 0
_path: Path | None = None


def init(data_dir: Path) -> None:
    global _path, _seq
    with _lock:
        if _path == Path(data_dir) / "activity_log.jsonl":
            return                                 # called on every portfolio read: a running action must stay running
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


def task_start(key: str, chain: str, kind: str, label: str, *, detail: str | None = None) -> None:
    """Register an active background/loading operation (pool scan, portfolio sync, auto check, plan)."""
    now = time.time()
    with _lock:
        _tasks[key] = {
            "key": key,
            "chain": chain,
            "kind": kind,
            "label": str(label)[:140],
            "detail": str(detail)[:200] if detail else None,
            "startedAt": now,
            "updatedAt": now,
        }


def task_update(key: str, detail: str | None = None, *, label: str | None = None) -> None:
    with _lock:
        t = _tasks.get(key)
        if not t:
            return
        if label is not None:
            t["label"] = str(label)[:140]
        if detail is not None:
            t["detail"] = str(detail)[:200]
        t["updatedAt"] = time.time()


def task_end(key: str) -> None:
    with _lock:
        _tasks.pop(key, None)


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
        tasks = [
            dict(t) for t in sorted(_tasks.values(), key=lambda x: x["startedAt"], reverse=True)
            if not chain or chain == "all" or t.get("chain") == chain
        ]
        return {
            "items": rows[:limit],
            "running": running,
            "tasks": tasks,
            "activeTasks": len(tasks),
            "serverTs": time.time(),
        }

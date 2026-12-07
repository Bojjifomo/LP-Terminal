"""Narrative research via local Claude Code CLI (`claude -p`), cached 6h per chain+token."""
from __future__ import annotations

import json
import shutil
import subprocess
import time
from pathlib import Path


def find_claude() -> str | None:
    return shutil.which("claude")


def _cache_file(data_dir: Path, chain: str, token: str) -> Path:
    safe = "".join(c for c in f"{chain}_{token.lower()}" if c.isalnum() or c in "_-")[:80]
    return Path(data_dir) / "narratives" / f"{safe}.json"


def cached(data_dir: Path, chain: str, token: str, max_age_hours: float = 6.0) -> dict | None:
    if not token:
        return None
    p = _cache_file(data_dir, chain, token)
    if not p.is_file():
        return None
    try:
        d = json.loads(p.read_text())
        if time.time() - float(d.get("ts") or 0) <= max_age_hours * 3600:
            return d
    except Exception:
        pass
    return None


def research(data_dir: Path, chain: str, token: str, symbol: str, timeout_sec: int = 180) -> dict:
    cli = find_claude()
    if not cli:
        return {"ok": False, "error": "Claude Code CLI (`claude`) tidak ditemukan di PATH"}
    prompt = (
        f"Riset cepat narasi token LP di chain {chain}: {symbol} (kontrak: {token}). "
        "Berikan ringkasan singkat dalam Bahasa Indonesia (maks 6 bullet): "
        "1) Apa project/meme-nya, 2) Katalis terbaru 7 hari terakhir, "
        "3) Risiko rug/unlock/kloningan, 4) Kesimpulan untuk LP (layak hold atau hit-and-run)."
    )
    try:
        cp = subprocess.run(
            [cli, "-p", prompt, "--allowedTools", "WebSearch,WebFetch"],
            capture_output=True, text=True, timeout=timeout_sec, check=False,
        )
        text = (cp.stdout or "").strip()
        if cp.returncode != 0 or not text:
            return {"ok": False, "error": (cp.stderr or text or f"exit {cp.returncode}")[:240]}
        res = {"ok": True, "chain": chain, "token": token, "symbol": symbol, "text": text, "ts": time.time()}
        p = _cache_file(data_dir, chain, token)
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(json.dumps(res, indent=1))
        return res
    except subprocess.TimeoutExpired:
        return {"ok": False, "error": f"timeout setelah {timeout_sec} detik"}
    except Exception as exc:
        return {"ok": False, "error": str(exc)[:240]}

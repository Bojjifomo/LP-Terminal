"""Common helpers and abstract interface for every chain adapter."""
from __future__ import annotations

import json
import os
import ssl
import subprocess
import threading
import time
import urllib.request
from pathlib import Path

from ..core import chains, filters

UA = "lp-terminal/1.0"


def ssl_context() -> ssl.SSLContext:
    try:
        import certifi
        return ssl.create_default_context(cafile=certifi.where())
    except Exception:
        return ssl.create_default_context()


def http_json(url: str, *, headers: dict | None = None, body: dict | None = None, timeout: int = 20) -> dict | list:
    hdrs = {"Accept": "application/json", "User-Agent": UA, **(headers or {})}
    data = None
    if body is not None:
        data = json.dumps(body).encode()
        hdrs.setdefault("Content-Type", "application/json")
    req = urllib.request.Request(url, data=data, headers=hdrs)
    with urllib.request.urlopen(req, timeout=timeout, context=ssl_context()) as r:
        return json.load(r)


def rank_ping(rows: list[dict], cfg: dict) -> list[dict]:
    """Unified PING screener across every chain."""
    p = cfg["ping"]
    band = cfg["flags"].get("volMcapBand") or [0.1, 3]
    cands = []
    for r in rows:
        v = r.get("verdict") or {}
        if p.get("requireGates", True) and v.get("level") not in ("OPEN", "CAREFUL"):
            continue
        if p.get("skipClones", True) and r.get("clone"):
            continue
        if p.get("minTvlUsd") and (r.get("tvlUsd") or 0) < p["minTvlUsd"]:
            continue
        if p.get("minMcapUsd") and (r.get("mcapUsd") or 0) < p["minMcapUsd"]:
            continue
        if p.get("maxMcapUsd") and r.get("mcapUsd") and r["mcapUsd"] > p["maxMcapUsd"]:
            continue
        if p.get("minPoolAgeHours") and r.get("ageHours") is not None and r["ageHours"] < p["minPoolAgeHours"]:
            continue
        if p.get("maxPoolAgeHours") and r.get("ageHours") is not None and r["ageHours"] > p["maxPoolAgeHours"]:
            continue
        if p.get("minFees1hUsd") and ((r.get("fees") or {}).get("1h") or 0) < p["minFees1hUsd"]:
            continue
        if p.get("minFeePctDay") and (((r.get("feePctDay") or {}).get("1h") or r.get("feePace24h") or 0) < p["minFeePctDay"]):
            continue
        if p.get("minVol24hUsd") and ((r.get("vol") or {}).get("24h") or 0) < p["minVol24hUsd"]:
            continue
        cands.append(r)

    sort_by = p.get("sortBy", "fee1hPct")

    def key_fn(r: dict):
        if sort_by == "volMcapFit":
            return filters.vol_mcap_fit(r.get("volMcap24h"), band)
        if sort_by == "fees1hUsd":
            return (r.get("fees") or {}).get("1h") or 0
        if sort_by == "volTvl1h":
            tvl = r.get("tvlUsd") or 0
            return (((r.get("vol") or {}).get("1h") or 0) / tvl) if tvl else 0
        if sort_by == "fee24hPct":
            return r.get("feePace24h") or 0
        return (r.get("feePctDay") or {}).get("1h") or 0

    cands.sort(key=key_fn, reverse=True)
    # One pool per symbol in PING
    picked, seen = [], set()
    for r in cands:
        sym = (r.get("symbol") or "").upper()
        if sym in seen:
            continue
        seen.add(sym)
        picked.append(r)
        if len(picked) >= int(p.get("top") or 10):
            break
    for i, r in enumerate(picked, 1):
        r["pingRank"] = i
    return picked


def ping_payload(ping_rows: list[dict], cfg: dict) -> dict:
    """Format PING result into the exact {rows, total, new, filter} object expected by app.js."""
    p = cfg["ping"]
    flt = (
        f"gates · TVL ≥ ${p.get('minTvlUsd') or 0:,.0f} · mcap ≥ ${p.get('minMcapUsd') or 0:,.0f}"
        + (f" ≤ ${p['maxMcapUsd']:,.0f}" if p.get("maxMcapUsd") else "")
        + f" · umur {p.get('minPoolAgeHours') or 0}-{p.get('maxPoolAgeHours') or '∞'}h · fee 1h ≥ ${p.get('minFees1hUsd') or 0}"
        + (f" · fee/hari ≥ {p['minFeePctDay']:g}%" if p.get("minFeePctDay") else "")
        + (f" · vol 24h ≥ ${p['minVol24hUsd']:,.0f}" if p.get("minVol24hUsd") else "")
        + f" · top {p.get('top', 10)} by {p.get('sortBy')}"
    )
    return {
        "rows": [{"pool": r["pool"], "symbol": r["symbol"], "rank": r["pingRank"]} for r in ping_rows],
        "total": len(ping_rows),
        "new": [],
        "filter": flt,
    }


def mark_clones(rows: list[dict]) -> None:
    """Flag tokens sharing a symbol with an older token contract on the same chain."""
    by_sym: dict[str, list[dict]] = {}
    for r in rows:
        sym = (r.get("symbol") or "").upper().strip()
        if sym:
            by_sym.setdefault(sym, []).append(r)
    for sym, grp in by_sym.items():
        toks = {}
        for r in grp:
            t = r.get("token")
            if not t:
                continue
            age = r.get("ageHours") or 0
            if t not in toks or age > toks[t]:
                toks[t] = age
        if len(toks) <= 1:
            continue
        oldest = max(toks.items(), key=lambda kv: kv[1])[0]
        for r in grp:
            if r.get("token") and r["token"] != oldest:
                r["clone"] = {"others": len(toks) - 1, "original": oldest}


def run_node(cmd: list[str], cwd: Path, timeout: int = 300, on_step=None, env: dict | None = None) -> dict:
    """Run a Node executor script, streaming stderr progress lines to on_step and parsing final JSON on stdout."""
    from lp_terminal.core.execution import child_env
    try:
        proc = subprocess.Popen(
            cmd, cwd=str(cwd), stdout=subprocess.PIPE, stderr=subprocess.PIPE,
            text=True, env=child_env({**os.environ, **(env or {})}),
        )
    except OSError:
        return {"ok": False, "error": "Node gagal dijalankan", "stage": "prepare", "sent": False, "retryable": True}
    from lp_terminal.core import backlog
    heard = backlog.tap(cmd[1] if len(cmd) > 1 else cmd[0])
    out_buf: list[str] = []
    err_buf: list[str] = []

    def _read_out():
        assert proc.stdout is not None
        for ln in proc.stdout:
            out_buf.append(ln)

    def _read_err():
        assert proc.stderr is not None
        for ln in proc.stderr:
            s = ln.strip()
            if s:
                err_buf.append(s)
                heard.line(s)
                if on_step and s.startswith("@@P "):       # same step format as the other three runners
                    try:
                        ev = json.loads(s[4:])
                        on_step(str(ev.get("msg") or ev.get("stage") or s[4:]), hash_=ev.get("hash"), ok=ev.get("ok"))
                        continue
                    except Exception:
                        pass
                if on_step:
                    on_step(s)

    t1 = threading.Thread(target=_read_out, daemon=True)
    t2 = threading.Thread(target=_read_err, daemon=True)
    t1.start()
    t2.start()
    try:
        proc.wait(timeout=timeout)
    except subprocess.TimeoutExpired:
        from lp_terminal.core.execution import unknown
        proc.kill()
        proc.wait()
        heard.done(proc.returncode, "".join(out_buf), timed_out=True)
        return unknown("timeout")
    t1.join(timeout=5)
    t2.join(timeout=5)
    heard.done(proc.returncode, "".join(out_buf))
    from lp_terminal.core.execution import final_result
    return final_result("".join(out_buf), proc.returncode)


def share(raw: int, pct: float) -> int:
    """That percentage of an exact token amount, rounded down."""
    return raw * round(pct * 100) // 10_000


class BaseAdapter:
    def __init__(self, chain_id: str, data_dir: Path):
        self.chain_id = chain_id
        self.meta = chains.get_chain(chain_id)
        self.data_dir = Path(data_dir) / chain_id
        self.data_dir.mkdir(parents=True, exist_ok=True)
        self._lock = threading.Lock()
        self._pools_cache: dict | None = None
        self._pf_cache: dict[str, dict] = {}

    def wallet_from_env(self) -> str:
        return os.environ.get(self.meta["envWallet"], "").strip()

    def key_configured(self) -> bool:
        return bool(os.environ.get(self.meta["envKey"], "").strip())

    def pools(self, cfg: dict, force: bool = False) -> dict:
        raise NotImplementedError

    def portfolio(self, wallet: str, cfg: dict, force: bool = False) -> dict:
        raise NotImplementedError

    def balances(self, wallet: str) -> dict:
        return {"ok": True, "wallet": wallet, "native": None, "quote": None,
                "nativeSymbol": self.meta["nativeSymbol"], "quoteSymbol": self.meta["defaultQuote"]}

    def swap_tokens(self, wallet: str) -> list[dict]:
        return []

    def swap_quote(self, wallet: str, token: str, pct: float, slippage: float) -> dict:
        return {"ok": False, "error": f"swap quote belum tersedia di {self.meta['name']}"}

    def execute(self, action: str, params: dict, wallet: str, cfg: dict, practice: bool, on_step=None) -> dict:
        return {"ok": False, "error": f"aksi {action} belum didukung di {self.meta['name']}"}

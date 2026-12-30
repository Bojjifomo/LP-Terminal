"""CLI entrypoint for LP Terminal (`python3 -m lp_terminal web`)."""
from __future__ import annotations

import argparse
import copy
import json
import os
from pathlib import Path

from .core import chains, settings

ROOT = Path(__file__).resolve().parent
REPO_ROOT = ROOT.parent
DATA = REPO_ROOT / "data"
CONFIG_FILE = ROOT / "config.json"


def _parse_env_file(p: Path):
    for ln in p.read_text(encoding="utf-8", errors="replace").splitlines():
        s = ln.strip().lstrip("\ufeff")
        if not s or s.startswith("#") or "=" not in s:
            continue
        k, v = s.split("=", 1)
        k = k.strip().lstrip("\ufeff")
        v = v.strip().strip('"').strip("'").strip("“”‘’")
        if k:
            yield k, v


def load_env(reload: bool = False) -> None:
    env_file = REPO_ROOT / ".env"
    if env_file.is_file():
        for k, v in _parse_env_file(env_file):
            if v and (reload or not os.environ.get(k)):
                os.environ[k] = v
    # Fallback only for keys still missing (never wipes RH_PRIVATE_KEY or overrides root .env)
    for sub in (REPO_ROOT / "elysium_terminal" / ".env", REPO_ROOT / "rh_terminal" / ".env"):
        if not sub.is_file():
            continue
        for k, v in _parse_env_file(sub):
            if v and not os.environ.get(k):
                os.environ[k] = v


def practice_mode() -> bool:
    raw = os.environ.get("LP_PRACTICE_MODE", "true").strip().lower()
    return raw not in ("0", "false", "no", "off")


def load_chain_config(chain_id: str, overlay: bool = True) -> dict:
    base = json.loads(CONFIG_FILE.read_text())
    overrides = (base.pop("chainOverrides", None) or {}).get(chain_id) or {}
    cfg = settings.deep_merge(base, overrides)
    if overlay:
        ov = settings.load_overlay(DATA / chain_id / "settings.json")
        cfg = settings.apply(cfg, ov)
    return cfg


def main(argv: list[str] | None = None) -> int:
    load_env()
    ap = argparse.ArgumentParser(prog="lp_terminal", description="Unified Multi-Chain LP Terminal (Elysium · RH · Solana DLMM)")
    sub = ap.add_subparsers(dest="cmd")

    w = sub.add_parser("web", help="Start the unified web terminal")
    w.add_argument("--host", default="0.0.0.0")
    w.add_argument("--port", type=int, default=int(os.environ.get("LP_WEB_PORT") or 8899))

    p = sub.add_parser("pools", help="Print top pools for a chain")
    p.add_argument("--chain", default="elysium", choices=list(chains.ALL_CHAINS))
    p.add_argument("--limit", type=int, default=10)

    args = ap.parse_args(argv)
    if args.cmd == "pools":
        from .adapters.evm.adapter import EvmAdapter
        from .adapters.solana.adapter import SolanaAdapter
        ad = SolanaAdapter(args.chain, DATA) if args.chain == "solana" else EvmAdapter(args.chain, DATA)
        cfg, data = load_chain_config(args.chain), None
        if args.chain in ("ink", "xlayer"):
            from importlib import import_module
            data = import_module(args.chain + "_terminal.engine").pools(cfg, force=True)
        data = data or ad.pools(cfg, force=True)
        for r in (data.get("rows") or [])[: args.limit]:
            f1 = (r.get("feePctDay") or {}).get("1h")
            print(f"{r['symbol']:12s} {r['quoteSymbol']:5s} TVL=${(r.get('tvlUsd') or 0):>10,.0f}  fee1h={(f1 or 0):>6.1f}%/d  {r['verdict']['level']}")
        return 0

    from . import web
    host = getattr(args, "host", "0.0.0.0")
    port = getattr(args, "port", int(os.environ.get("LP_WEB_PORT") or 8899))
    web.serve(host=host, port=port)
    return 0

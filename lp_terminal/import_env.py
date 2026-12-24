"""Import existing .env files from elysium_terminal, rh_terminal, and dlmm_terminal into LP-Terminal.

Usage:
  python3 -m lp_terminal.import_env
  python3 -m lp_terminal.import_env --elysium ~/Capstone1/elysium_terminal/.env --rh ~/Capstone1/rh_terminal/.env --dlmm ~/dlmm-flip-terminal/dlmm_terminal/.env

Safety:
- Never prints private keys or API tokens to stdout.
- Always sets LP_PRACTICE_MODE=true on import so you verify before going LIVE.
- Sets chmod 600 on every written .env file and backs up any previous .env to .env.bak.
"""
from __future__ import annotations

import argparse
import os
import shutil
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent


def parse_env(path: Path) -> dict[str, str]:
    out: dict[str, str] = {}
    if not path or not path.is_file():
        return out
    for ln in path.read_text(errors="replace").splitlines():
        s = ln.strip()
        if not s or s.startswith("#") or "=" not in s:
            continue
        k, v = s.split("=", 1)
        k = k.strip()
        v = v.strip().strip('"').strip("'")
        if k and v:
            out[k] = v
    return out


def _candidates(subpaths: list[str]) -> Path | None:
    home = Path.home()
    roots = [
        home,
        home / "Capstone1",
        home / "Desktop",
        home / "Desktop" / "Capstone1",
        home / "Documents",
        home / "Documents" / "Capstone1",
        home / "Projects",
        home / "Projects" / "Capstone1",
        home / "code",
        home / "code" / "Capstone1",
        home / "dlmm-flip-terminal",
        home / "Desktop" / "dlmm-flip-terminal",
        home / "Documents" / "dlmm-flip-terminal",
        REPO_ROOT.parent,
        REPO_ROOT.parent / "Capstone1",
        REPO_ROOT.parent / "dlmm-flip-terminal",
    ]
    seen = set()
    for r in roots:
        for sp in subpaths:
            p = (r / sp).resolve()
            if p in seen or p.parent == REPO_ROOT:
                continue
            seen.add(p)
            if p.is_file():
                return p
    return None


def find_sources(args) -> dict[str, Path | None]:
    ely = Path(args.elysium).expanduser() if args.elysium else _candidates(["elysium_terminal/.env"])
    rh = Path(args.rh).expanduser() if args.rh else _candidates(["rh_terminal/.env"])
    dlmm = Path(args.dlmm).expanduser() if args.dlmm else _candidates(["dlmm_terminal/.env", "dlmm-flip-terminal/dlmm_terminal/.env"])
    return {"elysium": ely if ely and ely.is_file() else None,
            "rh": rh if rh and rh.is_file() else None,
            "dlmm": dlmm if dlmm and dlmm.is_file() else None}


def build_merged(ely: dict[str, str], rh: dict[str, str], dlmm: dict[str, str], existing: dict[str, str] | None = None) -> dict[str, str]:
    ex = existing or {}
    tg_token = ely.get("ELYSIUM_TG_BOT_TOKEN") or rh.get("RH_TG_BOT_TOKEN") or dlmm.get("DLMM_TG_BOT_TOKEN") or ex.get("TELEGRAM_BOT_TOKEN", "")
    tg_chat = ely.get("ELYSIUM_TG_CHAT_ID") or rh.get("RH_TG_CHAT_ID") or dlmm.get("DLMM_TG_CHAT_ID") or ex.get("TELEGRAM_CHAT_ID", "")
    pin = ely.get("ELYSIUM_WEB_PIN") or rh.get("RH_WEB_PIN") or dlmm.get("DLMM_WEB_PIN") or ex.get("LP_WEB_PIN", "")
    allow_lan = ely.get("ELYSIUM_WEB_ALLOW_LAN") or rh.get("RH_WEB_ALLOW_LAN") or ex.get("LP_WEB_ALLOW_LAN", "false")

    merged = {
        "LP_PRACTICE_MODE": "true",
        "LP_WEB_PORT": ex.get("LP_WEB_PORT", "8899"),
        "LP_WEB_ALLOW_LAN": allow_lan or "false",
        "LP_WEB_PIN": pin,
        # Elysium
        "ELYSIUM_WALLET": ely.get("ELYSIUM_WALLET") or ex.get("ELYSIUM_WALLET", ""),
        "ELYSIUM_PRIVATE_KEY": ely.get("ELYSIUM_PRIVATE_KEY") or ex.get("ELYSIUM_PRIVATE_KEY", ""),
        "ELYSIUM_RPC_URL": ely.get("ELYSIUM_RPC_URL") or ex.get("ELYSIUM_RPC_URL", ""),
        "ELYSIUM_ALCHEMY_KEY": ely.get("ALCHEMY_API_KEY") or ex.get("ELYSIUM_ALCHEMY_KEY", ""),
        # RH
        "RH_WALLET": rh.get("RH_WALLET") or ex.get("RH_WALLET", ""),
        "RH_PRIVATE_KEY": rh.get("RH_PRIVATE_KEY") or ex.get("RH_PRIVATE_KEY", ""),
        "RH_RPC_URL": rh.get("RH_RPC_URL") or ex.get("RH_RPC_URL", ""),
        "RH_ALCHEMY_KEY": rh.get("ALCHEMY_API_KEY") or ex.get("RH_ALCHEMY_KEY", ""),
        # Solana DLMM
        "SOLANA_WALLET": dlmm.get("DLMM_WALLET") or dlmm.get("SOLANA_WALLET") or ex.get("SOLANA_WALLET", ""),
        "SOLANA_PRIVATE_KEY": dlmm.get("DLMM_PRIVATE_KEY") or dlmm.get("SOLANA_PRIVATE_KEY") or ex.get("SOLANA_PRIVATE_KEY", ""),
        "SOLANA_RPC_URL": dlmm.get("SOLANA_RPC_URL") or ex.get("SOLANA_RPC_URL", ""),
        "HELIUS_API_KEY": dlmm.get("HELIUS_API_KEY") or ex.get("HELIUS_API_KEY", ""),
        "JUPITER_API_KEY": dlmm.get("JUPITER_API_KEY") or ex.get("JUPITER_API_KEY", ""),
        # Shared Telegram
        "TELEGRAM_BOT_TOKEN": tg_token,
        "TELEGRAM_CHAT_ID": tg_chat,
    }
    # Everything else already in .env (BNB, Ink, limits set by hand) has no old terminal to come from: keep it.
    for k, v in ex.items():
        merged.setdefault(k, v)
    return merged


def _write_secret_file(path: Path, lines: list[str]) -> None:
    if path.is_file():
        shutil.copy2(path, path.with_suffix(path.suffix + ".bak"))
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("\n".join(lines) + "\n")
    try:
        os.chmod(path, 0o600)
    except OSError:
        pass


def import_all(repo_root: Path, sources: dict[str, Path | None]) -> dict:
    ely = parse_env(sources["elysium"]) if sources.get("elysium") else {}
    rh = parse_env(sources["rh"]) if sources.get("rh") else {}
    dlmm = parse_env(sources["dlmm"]) if sources.get("dlmm") else {}
    target = repo_root / ".env"
    existing = parse_env(target)
    merged = build_merged(ely, rh, dlmm, existing)

    lines = [
        "# Generated by lp_terminal.import_env (LP_PRACTICE_MODE=true for safety until cutover)",
        *[f"{k}={v}" for k, v in merged.items()],
    ]
    _write_secret_file(target, lines)

    # Also mirror chain-specific .env for embedded elysium_terminal & rh_terminal engines (forced practice mode)
    if sources.get("elysium") and (repo_root / "elysium_terminal").is_dir():
        e_lines = [f"{k}={'true' if k == 'ELYSIUM_PRACTICE_MODE' else v}" for k, v in ely.items()]
        if "ELYSIUM_PRACTICE_MODE" not in ely:
            e_lines.append("ELYSIUM_PRACTICE_MODE=true")
        _write_secret_file(repo_root / "elysium_terminal" / ".env", e_lines)
    if sources.get("rh") and (repo_root / "rh_terminal").is_dir():
        r_lines = [f"{k}={'true' if k == 'RH_PRACTICE_MODE' else v}" for k, v in rh.items()]
        if "RH_PRACTICE_MODE" not in rh:
            r_lines.append("RH_PRACTICE_MODE=true")
        _write_secret_file(repo_root / "rh_terminal" / ".env", r_lines)

    return {
        "target": str(target),
        "found": {k: str(v) if v else None for k, v in sources.items()},
        "configured": {
            "elysium": bool(merged["ELYSIUM_WALLET"] or merged["ELYSIUM_PRIVATE_KEY"]),
            "rh": bool(merged["RH_WALLET"] or merged["RH_PRIVATE_KEY"]),
            "solana": bool(merged["SOLANA_WALLET"] or merged["SOLANA_PRIVATE_KEY"]),
            "telegram": bool(merged["TELEGRAM_BOT_TOKEN"] and merged["TELEGRAM_CHAT_ID"]),
        },
    }


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="Import .env lama dari Elysium, RH, dan DLMM ke LP-Terminal")
    ap.add_argument("--elysium", help="Path ke elysium_terminal/.env")
    ap.add_argument("--rh", help="Path ke rh_terminal/.env")
    ap.add_argument("--dlmm", help="Path ke dlmm_terminal/.env")
    args = ap.parse_args(argv)
    sources = find_sources(args)
    res = import_all(REPO_ROOT, sources)
    print("=== Import .env ke LP-Terminal ===")
    for k, p in res["found"].items():
        print(f"  {k:8s}: {'✓ ' + p if p else '✗ tidak ditemukan (bisa isi manual lewat --' + k + ')'}")
    print("\nStatus konfigurasi (private key tidak pernah ditampilkan):")
    for k, ok in res["configured"].items():
        print(f"  {k:8s}: {'SIAP ✓' if ok else 'kosong'}")
    print(f"\nTersimpan di: {res['target']} (chmod 600, LP_PRACTICE_MODE=true)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

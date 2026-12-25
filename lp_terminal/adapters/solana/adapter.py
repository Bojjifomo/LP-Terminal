"""Solana Meteora DLMM Adapter (pools via Meteora API, quotes via Jupiter -> SOL)."""
from __future__ import annotations

import json
import os
import time
from pathlib import Path

from ...core import filters
from ..base import BaseAdapter, http_json, mark_clones, ping_payload, rank_ping, run_node
from . import jupiter

EXECUTOR_DIR = Path(__file__).resolve().parents[2] / "executors" / "solana"
USDC_MINT = jupiter.USDC_MINT
WSOL_MINT = jupiter.WSOL_MINT


def _sol_rpc_url() -> str:
    env_rpc = os.environ.get("SOLANA_RPC_URL", "").strip()
    if env_rpc:
        return env_rpc
    helius = os.environ.get("HELIUS_API_KEY", "").strip()
    if helius:
        return f"https://mainnet.helius-rpc.com/?api-key={helius}"
    return "https://api.mainnet-beta.solana.com"


def _sol_rpc(method: str, params: list, timeout: int = 12):
    j = http_json(_sol_rpc_url(), body={"jsonrpc": "2.0", "id": 1, "method": method, "params": params}, timeout=timeout)
    if isinstance(j, dict) and "result" in j:
        return j["result"]
    raise RuntimeError(f"Solana RPC failed: {(j or {}).get('error')}")


def held(wallet: str, mint: str) -> tuple[int, int]:
    """What the wallet holds of one mint, over all its accounts (the sum sell.mjs checks against), and the decimals."""
    res = _sol_rpc("getTokenAccountsByOwner", [wallet, {"mint": mint}, {"encoding": "jsonParsed", "commitment": "confirmed"}])
    amounts = [a["account"]["data"]["parsed"]["info"]["tokenAmount"] for a in res["value"]]
    return sum(int(a["amount"]) for a in amounts), int(amounts[0]["decimals"]) if amounts else 0


def share(raw: int, pct: float) -> int:
    return raw * round(pct * 100) // 10_000


class SolanaAdapter(BaseAdapter):
    def pools(self, cfg: dict, force: bool = False) -> dict:
        now = time.time()
        with self._lock:
            if not force and self._pools_cache and now - self._pools_cache["t"] < 45:
                return self._pools_cache["data"]

        size_usd = filters.planned_size_usd(cfg)
        q_setting = str(cfg.get("universe", {}).get("quotes") or "USDC+SOL").upper()
        allowed = {x.strip() for x in q_setting.split("+") if x.strip()}
        url = "https://dlmm-api.meteora.ag/pair/all_with_pagination?limit=150&sort_key=feetvlratio&order_by=desc&hide_low_tvl=2000"
        raw = []
        try:
            j = http_json(url, timeout=22)
            raw = j.get("pairs") if isinstance(j, dict) else (j if isinstance(j, list) else [])
        except Exception:
            raw = []

        rows = []
        for p in raw:
            name = str(p.get("name") or "")
            parts = [x.strip() for x in name.split("-")]
            sym_x, sym_y = (parts[0], parts[1]) if len(parts) >= 2 else (name, "SOL")
            mint_x, mint_y = p.get("mint_x") or "", p.get("mint_y") or ""
            qsym = sym_y.upper()
            if qsym not in allowed and sym_x.upper() in allowed:
                sym_x, sym_y = sym_y, sym_x
                mint_x, mint_y = mint_y, mint_x
                qsym = sym_y.upper()
            if qsym not in allowed:
                continue
            tvl = float(p.get("liquidity") or 0) or None
            fees_obj = p.get("fees") or {}
            vol_obj = p.get("volume") or {}
            f1 = float(fees_obj.get("hour_1") or 0)
            f24 = float(fees_obj.get("hour_24") or p.get("fees_24h") or 0)
            v1 = float(vol_obj.get("hour_1") or 0)
            v24 = float(vol_obj.get("hour_24") or p.get("trade_volume_24h") or 0)
            lp_fee_pct = float(p.get("base_fee_percentage") or 0.25)
            bin_step = int(p.get("bin_step") or 0)
            fee_pct_day = {
                "5m": None,
                "1h": (f1 / tvl * 100 * 24) if tvl else None,
                "6h": None,
                "24h": (f24 / tvl * 100) if tvl else None,
            }
            row = {
                "chain": "solana",
                "pool": p.get("address") or "",
                "token": mint_x,
                "quote": mint_y,
                "symbol": sym_x,
                "quoteSymbol": qsym,
                "dex": f"DLMM {bin_step}bp",
                "binStep": bin_step,
                "lpFeePct": lp_fee_pct,
                "tvlUsd": tvl,
                "mcapUsd": None,
                "priceUsd": float(p.get("current_price") or 0) or None,
                "vol": {"5m": 0, "1h": v1, "6h": 0, "24h": v24},
                "fees": {"5m": 0, "1h": f1, "6h": 0, "24h": f24},
                "feePctDay": fee_pct_day,
                "swaps": {"1h": None},
                "chg": {"5m": None, "1h": None, "6h": None, "24h": None},
                "txns": {},
                "ageHours": None,
                "url": f"https://app.meteora.ag/dlmm/{p.get('address') or ''}",
            }
            rows.append(row)

        mark_clones(rows)
        for r in rows:
            r["verdict"] = filters.evaluate(r, cfg, now, size_usd=size_usd)
        ping_rows = rank_ping(rows, cfg)
        rows.sort(key=lambda r: ((r.get("feePctDay") or {}).get("1h") or -1), reverse=True)
        data = {
            "chain": "solana", "t": now,
            "rows": rows[: int(cfg["scan"].get("maxPools") or 150)],
            "ping": ping_payload(ping_rows, cfg),
            "sizeUsd": size_usd,
            "maxPositionUsd": filters.max_position_usd(cfg),
        }
        with self._lock:
            self._pools_cache = {"t": now, "data": data}
        return data

    def balances(self, wallet: str) -> dict:
        if not wallet:
            return super().balances(wallet)
        try:
            sol_res = _sol_rpc("getBalance", [wallet])
            sol = (sol_res.get("value") or 0) / 1e9
            tok_res = _sol_rpc("getTokenAccountsByOwner", [wallet, {"mint": USDC_MINT}, {"encoding": "jsonParsed"}])
            usdc = sum(
                float((((a.get("account") or {}).get("data") or {}).get("parsed") or {}).get("info", {}).get("tokenAmount", {}).get("uiAmount") or 0)
                for a in (tok_res.get("value") or [])
            )
            return {"ok": True, "wallet": wallet, "native": round(sol, 6), "quote": round(usdc, 4),
                    "nativeSymbol": "SOL", "quoteSymbol": "USDC"}
        except Exception as exc:
            return {"ok": False, "wallet": wallet, "error": str(exc)[:180], "nativeSymbol": "SOL", "quoteSymbol": "USDC"}

    def portfolio(self, wallet: str, cfg: dict, force: bool = False) -> dict:
        now = time.time()
        bal = self.balances(wallet) if wallet else {}
        pos_file = self.data_dir / "positions.json"
        tracked = []
        if pos_file.is_file():
            try:
                tracked = json.loads(pos_file.read_text())
            except Exception:
                tracked = []
        return {
            "chain": "solana", "t": now, "wallet": wallet, "rows": tracked,
            "netUsd": sum(float(r.get("valueUsd") or 0) for r in tracked),
            "feesUsd": sum(float(r.get("feesUsd") or 0) for r in tracked),
            "pnlUsd": sum(float(r.get("pnlUsd") or 0) for r in tracked),
            "depositUsd": sum(float(r.get("depositUsd") or 0) for r in tracked),
            "balances": bal, "partial": False,
        }

    def swap_tokens(self, wallet: str) -> list[dict]:
        if not wallet:
            return []
        try:
            res = _sol_rpc("getTokenAccountsByOwner", [
                wallet, {"programId": "TokenkegQfeZyiNwAJbNbGKPFXCWuBvf9Ss623VQ5DA"}, {"encoding": "jsonParsed"},
            ])
            out = []
            for a in res.get("value") or []:
                info = (((a.get("account") or {}).get("data") or {}).get("parsed") or {}).get("info") or {}
                mint = info.get("mint") or ""
                if not mint or mint in (USDC_MINT, WSOL_MINT):
                    continue
                ta = info.get("tokenAmount") or {}
                raw = int(ta.get("amount") or 0)
                if raw <= 0:
                    continue
                out.append({
                    "chain": "solana", "token": mint, "symbol": mint[:6] + "…",
                    "raw": str(raw), "decimals": int(ta.get("decimals") or 6),
                    "balance": float(ta.get("uiAmount") or 0), "priceUsd": None, "valueUsd": 0,
                })
            return out
        except Exception:
            return []

    def swap_quote(self, wallet: str, token: str, pct: float, slippage: float) -> dict:
        mint = str(token or "").strip()
        if len(mint) < 32:
            return {"ok": False, "error": "mint Solana tidak valid"}
        try:
            raw, decimals = held(wallet, mint) if wallet else (0, 0)
        except Exception:
            return {"ok": False, "error": "saldo token belum bisa dibaca, coba lagi"}
        if raw <= 0:
            return {"ok": False, "error": "saldo token di wallet Solana 0"}
        sell_raw = share(raw, max(1.0, min(100.0, pct)))
        out = {"ok": True, "chain": "solana", "token": mint, "symbol": mint[:6] + "…",
               "amount": sell_raw / 10 ** decimals, "quote": "SOL", "slippagePct": slippage}
        try:
            from ...engines import _last_sol_usd
            j = jupiter.quote(mint, WSOL_MINT, sell_raw, int(round(slippage * 100)))      # sell.mjs sells to SOL
            got = j["amountOut"] / 1e9
            sol_usd = _last_sol_usd()
            worst = got * (1 - slippage / 100)
            out.update(kyber={"out": got, "min": worst, "dexes": j["dexes"], "gasUsd": None},
                       outUsd=got * sol_usd if sol_usd else None, minUsd=worst * sol_usd if sol_usd else None)
            return out
        except Exception as exc:
            return {**out, "kyber": None, "error": str(exc)[:180]}

    def execute(self, action: str, params: dict, wallet: str, cfg: dict, practice: bool, on_step=None) -> dict:
        if practice:
            if on_step:
                on_step(f"[practice] simulasi {action} di Solana DLMM ({params.get('symbol') or params.get('token') or params.get('pool') or ''})")
            return {"ok": True, "dryRun": True, "practice": True, "chain": "solana", "action": action,
                    "note": f"Simulasi {action} di Solana DLMM lolos (LP_PRACTICE_MODE=true)"}
        cli = EXECUTOR_DIR / "cli.mjs"
        if not cli.is_file():
            return {"ok": False, "error": "Solana executor cli.mjs belum tersedia"}
        cmd = ["node", str(cli), "--action", action, "--params", json.dumps(params)]
        return run_node(cmd, EXECUTOR_DIR, timeout=300, on_step=on_step)

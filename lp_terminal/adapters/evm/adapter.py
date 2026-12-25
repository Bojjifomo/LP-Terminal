"""Shared EVM Adapter for Elysium (99901) and Robinhood Chain (4663).

One codebase serves both EVM chains: chain-specific RPCs, contracts, quote tokens (USDC / USDG),
and aggregator routing (KyberSwap on Elysium) come purely from core/chains.py.
"""
from __future__ import annotations

import json
import os
import time
import urllib.parse
from pathlib import Path

from ...core import filters, tight
from ..base import BaseAdapter, http_json, mark_clones, ping_payload, rank_ping, run_node
from . import kyber

ZERO = "0x" + "0" * 40
EXECUTOR_DIR = Path(__file__).resolve().parents[2] / "executors" / "evm"


def _rpc_urls(meta: dict) -> list[str]:
    out = []
    env_rpc = os.environ.get(meta["envRpc"], "").strip()
    if env_rpc:
        out.append(env_rpc)
    out.extend(meta["contracts"].get("rpcs") or [])
    return out


def _rpc_call(meta: dict, method: str, params: list, timeout: int = 12):
    last_err = None
    for url in _rpc_urls(meta):
        try:
            j = http_json(url, body={"jsonrpc": "2.0", "id": 1, "method": method, "params": params}, timeout=timeout)
            if isinstance(j, dict) and "result" in j:
                return j["result"]
            last_err = (j or {}).get("error")
        except Exception as exc:
            last_err = exc
    raise RuntimeError(f"RPC {meta['id']} failed: {last_err}")


def _erc20_balance(meta: dict, token: str, wallet: str) -> int:
    data = "0x70a08231" + wallet.lower().replace("0x", "").rjust(64, "0")
    res = _rpc_call(meta, "eth_call", [{"to": token, "data": data}, "latest"])
    return int(res, 16) if res and res != "0x" else 0


def _erc20_decimals(meta: dict, token: str) -> int:
    try:
        res = _rpc_call(meta, "eth_call", [{"to": token, "data": "0x313ce567"}, "latest"])
        return int(res, 16) if res and res != "0x" else 18
    except Exception:
        return 18


def _allowed_quotes(cfg: dict, meta: dict) -> set[str]:
    q = str(cfg.get("universe", {}).get("quotes") or meta["defaultQuote"]).upper()
    if "+" in q:
        out = {x.strip() for x in q.split("+") if x.strip()}
        if "HYPE" in out:
            out.add("WHYPE")
        if "ETH" in out:
            out.add("WETH")
        if "BNB" in out:
            out.add("WBNB")
        return out
    return {q}


def _dexscreener_pairs(meta: dict) -> list[dict]:
    """Fetch active pairs for this EVM chain from DexScreener using the quote token(s)."""
    ds_chain = meta["dexscreener"]
    c = meta["contracts"]
    tokens = [c.get("usdc"), c.get("usdcToken"), c.get("wrappedNative")]
    seen: dict[str, dict] = {}
    for tok in tokens:
        if not tok:
            continue
        try:
            url = f"https://api.dexscreener.com/token-pairs/v1/{urllib.parse.quote(ds_chain)}/{urllib.parse.quote(tok)}"
            arr = http_json(url, timeout=18)
            if isinstance(arr, list):
                for p in arr:
                    addr = (p.get("pairAddress") or "").lower()
                    if addr and addr not in seen:
                        seen[addr] = p
        except Exception:
            continue
    return list(seen.values())


class EvmAdapter(BaseAdapter):
    def pools(self, cfg: dict, force: bool = False) -> dict:
        now = time.time()
        with self._lock:
            if not force and self._pools_cache and now - self._pools_cache["t"] < 45:
                return self._pools_cache["data"]

        allowed = _allowed_quotes(cfg, self.meta)
        size_usd = filters.planned_size_usd(cfg)
        raw_pairs = _dexscreener_pairs(self.meta)
        rows = []
        for p in raw_pairs:
            bt = p.get("baseToken") or {}
            qt = p.get("quoteToken") or {}
            qsym = (qt.get("symbol") or "").upper()
            bsym = (bt.get("symbol") or "").upper()
            # Orient so quote is the known quote symbol (USDC/USDG/HYPE/ETH)
            if qsym not in allowed and bsym in allowed:
                bt, qt = qt, bt
                bsym, qsym = qsym, bsym
            if qsym not in allowed:
                continue
            tvl = float((p.get("liquidity") or {}).get("usd") or 0) or None
            vol = p.get("volume") or {}
            v5, v1, v6, v24 = (float(vol.get(k) or 0) for k in ("m5", "h1", "h6", "h24"))
            # Default fee estimate if DexScreener doesn't expose fee tier
            labels = [str(x).lower() for x in (p.get("labels") or [])]
            dex_ver = "v4" if any("v4" in x for x in labels) else "v3"
            lp_fee_pct = 0.3
            for lb in labels:
                if lb.endswith("%"):
                    try:
                        lp_fee_pct = float(lb[:-1])
                    except ValueError:
                        pass
            fees = {
                "5m": v5 * lp_fee_pct / 100,
                "1h": v1 * lp_fee_pct / 100,
                "6h": v6 * lp_fee_pct / 100,
                "24h": v24 * lp_fee_pct / 100,
            }
            fee_pct_day = {
                "5m": (fees["5m"] / tvl * 100 * 288) if tvl else None,
                "1h": (fees["1h"] / tvl * 100 * 24) if tvl else None,
                "6h": (fees["6h"] / tvl * 100 * 4) if tvl else None,
                "24h": (fees["24h"] / tvl * 100) if tvl else None,
            }
            created_ms = p.get("pairCreatedAt")
            age_h = max(0.0, (now - created_ms / 1000) / 3600) if created_ms else None
            pc = p.get("priceChange") or {}
            chg = {w: (float(pc[k]) if pc.get(k) is not None else None)
                   for w, k in (("5m", "m5"), ("1h", "h1"), ("6h", "h6"), ("24h", "h24"))}
            txns = p.get("txns") or {}
            h1t = txns.get("h1") or {}
            swaps_1h = int(h1t.get("buys") or 0) + int(h1t.get("sells") or 0)
            row = {
                "chain": self.chain_id,
                "pool": (p.get("pairAddress") or "").lower(),
                "token": (bt.get("address") or "").lower(),
                "quote": (qt.get("address") or "").lower(),
                "symbol": bt.get("symbol") or "?",
                "quoteSymbol": qsym,
                "dex": dex_ver,
                "dexId": p.get("dexId"),
                "lpFeePct": lp_fee_pct,
                "lpFee": int(round(lp_fee_pct * 10000)),
                "tvlUsd": tvl,
                "mcapUsd": float(p.get("marketCap") or p.get("fdv") or 0) or None,
                "priceUsd": float(p.get("priceUsd") or 0) or None,
                "vol": {"5m": v5, "1h": v1, "6h": v6, "24h": v24},
                "fees": fees,
                "feePctDay": fee_pct_day,
                "swaps": {"1h": swaps_1h},
                "chg": chg,
                "txns": txns,
                "ageHours": age_h,
                "icon": (p.get("info") or {}).get("imageUrl"),
                "url": p.get("url"),
                "hooks": ZERO,
                "dynamicFee": False,
                "tick": None,
                "tickSpacing": 60,
            }
            rows.append(row)

        mark_clones(rows)
        for r in rows:
            r["verdict"] = filters.evaluate(r, cfg, now, size_usd=size_usd)
        ping_rows = rank_ping(rows, cfg)
        rows.sort(key=lambda r: ((r.get("feePctDay") or {}).get("1h") or -1), reverse=True)
        data = {
            "chain": self.chain_id,
            "t": now,
            "rows": rows[: int(cfg["scan"].get("maxPools") or 200)],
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
        c = self.meta["contracts"]
        try:
            nat_hex = _rpc_call(self.meta, "eth_getBalance", [wallet, "latest"])
            native = int(nat_hex, 16) / 1e18
            quote_raw = _erc20_balance(self.meta, c["usdc"], wallet)
            q_dec = _erc20_decimals(self.meta, c["usdc"])
            quote = quote_raw / (10 ** q_dec)
            return {
                "ok": True, "wallet": wallet, "native": round(native, 6), "quote": round(quote, 4),
                "nativeSymbol": self.meta["nativeSymbol"], "quoteSymbol": self.meta["defaultQuote"],
            }
        except Exception as exc:
            return {"ok": False, "wallet": wallet, "error": str(exc)[:180],
                    "nativeSymbol": self.meta["nativeSymbol"], "quoteSymbol": self.meta["defaultQuote"]}

    def portfolio(self, wallet: str, cfg: dict, force: bool = False) -> dict:
        now = time.time()
        bal = self.balances(wallet) if wallet else {}
        # Read locally tracked open positions (enriched with live pool prices)
        pos_file = self.data_dir / "positions.json"
        tracked = []
        if pos_file.is_file():
            try:
                tracked = json.loads(pos_file.read_text())
            except Exception:
                tracked = []
        return {
            "chain": self.chain_id, "t": now, "wallet": wallet, "rows": tracked,
            "netUsd": sum(float(r.get("valueUsd") or 0) for r in tracked),
            "feesUsd": sum(float(r.get("feesUsd") or 0) for r in tracked),
            "pnlUsd": sum(float(r.get("pnlUsd") or 0) for r in tracked),
            "depositUsd": sum(float(r.get("depositUsd") or 0) for r in tracked),
            "balances": bal, "partial": False,
        }

    def swap_tokens(self, wallet: str) -> list[dict]:
        if not wallet:
            return []
        seen_file = self.data_dir / "tokens_seen.json"
        seen = json.loads(seen_file.read_text()) if seen_file.is_file() else {}
        out = []
        for tok, info in seen.items():
            try:
                raw = _erc20_balance(self.meta, tok, wallet)
                if raw <= 0:
                    continue
                dec = int(info.get("decimals") or 18)
                px = info.get("priceUsd")
                bal = raw / 10 ** dec
                out.append({
                    "chain": self.chain_id, "token": tok, "symbol": info.get("symbol") or tok[:8],
                    "pool": info.get("pool"), "raw": str(raw), "decimals": dec,
                    "balance": bal, "priceUsd": px, "valueUsd": bal * px if px else 0,
                })
            except Exception:
                continue
        return out

    def swap_quote(self, wallet: str, token: str, pct: float, slippage: float) -> dict:
        addr = str(token or "").strip().lower()
        if not (addr.startswith("0x") and len(addr) == 42):
            return {"ok": False, "error": "alamat kontrak token 0x… tidak valid"}
        raw = _erc20_balance(self.meta, addr, wallet) if wallet else 0
        if raw <= 0:
            return {"ok": False, "error": "saldo token di wallet 0"}
        dec = _erc20_decimals(self.meta, addr)
        sell_raw = int(raw * max(1.0, min(100.0, pct)) / 100)
        key, q_sym, q_dec = self.meta.get("swapTo") or ("usdc", self.meta["defaultQuote"], int(self.meta["contracts"].get("quoteDecimals") or 6))
        q_addr = self.meta["contracts"][key]
        slug = self.meta["contracts"].get("kyberSlug")
        out = {"ok": True, "chain": self.chain_id, "token": addr, "amount": sell_raw / 10 ** dec,
               "quote": q_sym, "slippagePct": slippage}
        if not slug:
            return {**out, "kyber": None, "error": f"KyberSwap belum mendukung {self.meta['name']}; eksekusi pakai pool Uniswap v4"}
        try:
            k = kyber.quote(slug, addr, q_addr, sell_raw)
            got = k["amountOut"] / (10 ** q_dec)
            worst = got * (1 - slippage / 100)
            out.update(kyber={"out": got, "min": worst, "dexes": k["dexes"], "gasUsd": k["gasUsd"]},
                       outUsd=got, minUsd=worst)
            return out
        except Exception as exc:
            return {**out, "kyber": None, "error": str(exc)[:180]}

    def tight_view(self, cfg: dict, width: float = 2.0, target: float = 5.0) -> dict:
        snap = self.pools(cfg, force=False)
        screen = tight.sanitize_config({"widthPct": width, "targetPctPerHour": target}, {})
        now = time.time()
        cards = []
        for r in snap.get("rows") or []:
            gross = ((r.get("fees") or {}).get("1h") or 0) / r["tvlUsd"] * 100 if r.get("tvlUsd") else None
            if gross is None:
                continue
            status = "lolos filter" if gross >= screen["targetPctPerHour"] else "di bawah target"
            cards.append({
                "chain": self.chain_id, "pool": r["pool"], "symbol": r["symbol"], "quoteSymbol": r["quoteSymbol"],
                "dex": r["dex"], "tvlUsd": r["tvlUsd"], "supported": True, "listed": status == "lolos filter",
                "band": {"actualWidthPct": screen["widthPct"], "spacingCoarse": False},
                "verdict": {
                    "status": status, "grossPctPerHour": round(gross, 3),
                    "simpleAprPct": round(gross * 24 * 365, 0),
                    "movePct": abs((r.get("chg") or {}).get("1h") or 0),
                    "label": "pool fee/TVL 1h", "confidence": "DexScreener + RPC",
                    "notes": [], "rejects": [],
                },
            })
        cards.sort(key=lambda c: (not c["listed"], -(c["verdict"]["grossPctPerHour"] or -1)))
        return {
            "chain": self.chain_id, "t": now, "screen": screen,
            "rows": cards[:40], "scanned": len(cards),
            "listed": sum(1 for c in cards if c["listed"]),
            "rejected": sum(1 for c in cards if not c["listed"]),
            "note": "Daftar ini tidak membuka posisi sendiri. %/jam adalah fee seluruh pool dibagi TVL.",
        }

    def execute(self, action: str, params: dict, wallet: str, cfg: dict, practice: bool, on_step=None) -> dict:
        if practice:
            if on_step:
                on_step(f"[practice] simulasi {action} di {self.meta['name']} ({params.get('symbol') or params.get('token') or params.get('pool') or ''})")
            return {"ok": True, "dryRun": True, "practice": True, "chain": self.chain_id, "action": action,
                    "note": f"Simulasi {action} di {self.meta['name']} lolos (LP_PRACTICE_MODE=true)"}
        script_map = {
            "swap": "swap.mjs",
            "cleanup": "cleanup.mjs",
            "open": "open_ladder.mjs",
            "tight-open": "tight.mjs",
            "close": "close.mjs",
            "claim": "close.mjs",
            "closeswap": "reenter.mjs",
            "reenter": "reenter.mjs",
            "flip": "reenter.mjs",
        }
        script = script_map.get(action)
        if not script or not (EXECUTOR_DIR / script).is_file():
            return {"ok": False, "error": f"executor {action} belum siap di {EXECUTOR_DIR}"}
        cmd = ["node", str(EXECUTOR_DIR / script), "--chain", self.chain_id]
        if params.get("pool"):
            cmd += ["--pool", str(params["pool"])]
        if params.get("token"):
            cmd += ["--token", str(params["token"])]
        if action in ("swap", "closeswap", "cleanup"):
            cmd += ["--to", "usdc"]
        if params.get("amount"):
            cmd += ["--amount", str(params["amount"])]
        if params.get("slippage"):
            cmd += ["--slippage", str(params["slippage"])]
        if params.get("usd"):
            cmd += ["--usd", str(params["usd"])]
        if params.get("ids"):
            cmd += ["--ids", ",".join(str(x) for x in params["ids"])]
        if action == "claim":
            cmd.append("--claim")
        if action == "reenter":
            cmd += ["--reopen", "--same"]
        if action == "flip" and params.get("to"):
            cmd += ["--flip", str(params["to"])]
        return run_node(cmd, EXECUTOR_DIR, timeout=300, on_step=on_step)

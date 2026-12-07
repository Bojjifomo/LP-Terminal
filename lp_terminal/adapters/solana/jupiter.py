"""Jupiter swap quotes for Solana tokens -> USDC."""
from __future__ import annotations

import urllib.parse

from ..base import http_json

USDC_MINT = "EPjFWdd5AufqSSqeM2qN1xzybapC8G4wEGGkZwyTDt1v"
WSOL_MINT = "So11111111111111111111111111111111111111112"


def quote(input_mint: str, output_mint: str, amount_raw: int, slippage_bps: int = 100) -> dict:
    qs = urllib.parse.urlencode({
        "inputMint": input_mint,
        "outputMint": output_mint,
        "amount": str(amount_raw),
        "slippageBps": str(max(1, slippage_bps)),
    })
    url = f"https://lite-api.jup.ag/swap/v1/quote?{qs}"
    j = http_json(url, timeout=20)
    if not isinstance(j, dict) or not j.get("outAmount"):
        raise RuntimeError(f"Jupiter: {(j or {}).get('error') or 'no route'}")
    dexes = []
    for step in j.get("routePlan") or []:
        lbl = (step.get("swapInfo") or {}).get("label")
        if lbl and lbl not in dexes:
            dexes.append(lbl)
    return {
        "amountOut": int(j["outAmount"]),
        "priceImpactPct": float(j.get("priceImpactPct") or 0) * 100,
        "dexes": dexes,
    }

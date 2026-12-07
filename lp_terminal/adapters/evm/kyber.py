"""KyberSwap aggregator quotes for EVM chains (e.g. Elysium -> USDC)."""
from __future__ import annotations

import urllib.parse

from ..base import http_json

NATIVE = "0xEeeeeEeeeEeEeeEeEeEeeEEEeeeeEeeeeeeeEEeE"
ZERO = "0x" + "0" * 40
CLIENT = "lp-terminal"


def quote(chain_slug: str, token_in: str, token_out: str, amount: int) -> dict:
    addr = lambda a: NATIVE if a.lower() == ZERO else a
    qs = urllib.parse.urlencode({
        "tokenIn": addr(token_in),
        "tokenOut": addr(token_out),
        "amountIn": str(amount),
        "gasInclude": "true",
    })
    url = f"https://aggregator-api.kyberswap.com/{chain_slug}/api/v1/routes?{qs}"
    j = http_json(url, headers={"x-client-id": CLIENT}, timeout=20)
    if not isinstance(j, dict) or j.get("code") != 0 or not (j.get("data") or {}).get("routeSummary"):
        raise RuntimeError(f"KyberSwap: {(j or {}).get('message') or 'no route'}")
    rs = j["data"]["routeSummary"]
    dexes = []
    for leg in rs.get("route") or []:
        for hop in (leg if isinstance(leg, list) else [leg]):
            if hop and hop.get("exchange") and hop["exchange"] not in dexes:
                dexes.append(hop["exchange"])
    return {
        "amountOut": int(rs["amountOut"]),
        "amountInUsd": float(rs.get("amountInUsd") or 0) or None,
        "dexes": dexes,
        "gasUsd": float(rs.get("gasUsd") or 0) or None,
    }

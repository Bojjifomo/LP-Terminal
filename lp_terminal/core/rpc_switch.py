"""Another RPC for the next try of a stop loss, when the usual one keeps refusing.

Only the address changes. The pre-sign checks, the interlock and the executor stay the same.
"""
from __future__ import annotations

import os

from . import chains, execution

_ENV = {c: chains.CHAINS[c]["envRpc"] for c in ("elysium", "rh", "solana", "bnb", "ink", "xlayer")}


def _public(chain: str) -> list[str]:
    if chain == "elysium":
        return ["https://rpc.elysium.kinetiq.xyz"]
    if chain == "rh":
        from lp_terminal.adapters.rh.chain import PUBLIC_RPCS
        return list(PUBLIC_RPCS)
    if chain == "solana":
        return ["https://api.mainnet-beta.solana.com"]
    return list(chains.CHAINS[chain]["contracts"]["rpcs"])


def choice(chain: str, attempt: int) -> dict:
    """{} on the first try (the configured RPC), then each other address in turn, then the first again."""
    if attempt <= 0 or chain not in _ENV:
        return {}
    own = (os.environ.get(_ENV[chain]) or "").strip()
    others = [u for u in dict.fromkeys(_public(chain)) if u and u != own]
    n = attempt % (len(others) + 1)
    return {_ENV[chain]: others[n - 1]} if n else {}


class using:
    """with rpc_switch.using(chain, attempt): the probe and the executor of this one trade use that address."""

    def __init__(self, chain: str, attempt: int):
        self.env = choice(chain, attempt)

    def __enter__(self):
        self.token = execution.rpc_env.set(self.env or None)
        return self.env

    def __exit__(self, *_):
        execution.rpc_env.reset(self.token)

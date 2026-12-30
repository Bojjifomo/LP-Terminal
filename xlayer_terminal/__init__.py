"""X Layer (196). It runs the same code as Ink, loaded a second time under this name.

`from xlayer_terminal import engine` reads ink_terminal/engine.py; every file there takes its chain from its package name
and everything that differs (contracts, RPC limits, coins, swap route) from `core/chains.py` and `executor/lib.mjs`.
So a fix for one chain is a fix for both, and neither can see the other's data or key.
"""
from pathlib import Path

__path__ = [str(Path(__file__).resolve().parents[1] / "ink_terminal")]

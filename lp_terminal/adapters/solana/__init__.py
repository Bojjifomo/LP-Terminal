"""Solana (Meteora DLMM): pool table, positions, sizing, exit rules, Jupiter, and the bridge to its executor.

The code lives here; what it saved stays in `dlmm_terminal/data`, where it always was."""
from pathlib import Path

REPO = Path(__file__).resolve().parents[3]
HOME = REPO / "dlmm_terminal"
DATA = HOME / "data"

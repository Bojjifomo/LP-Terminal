"""Elysium (99901): chain reads, swap index, pool table, positions, rules and the bridge to its executor.

The code lives here; what it saved stays in `elysium_terminal/data`, where it always was."""
from pathlib import Path

REPO = Path(__file__).resolve().parents[3]
HOME = REPO / "elysium_terminal"
DATA = HOME / "data"

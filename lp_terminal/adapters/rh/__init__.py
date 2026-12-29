"""Robinhood Chain (4663): chain reads, swap index, pool table, positions, and the bridge to its executor.

The code lives here; what it saved stays where it always was. `rh_terminal/data` holds the swap index, the
watchlist, the tokens a ladder has held and the journals, and other tools read that folder."""
from pathlib import Path

REPO = Path(__file__).resolve().parents[3]
HOME = REPO / "rh_terminal"
DATA = HOME / "data"

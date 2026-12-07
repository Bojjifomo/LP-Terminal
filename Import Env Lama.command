#!/bin/bash
# Double-click di Finder: otomatis tarik .env dari Elysium, RH, dan DLMM Terminal ke LP-Terminal/.env.
# Aman: private key tidak pernah dicetak di layar, file dikunci chmod 600, dan LP_PRACTICE_MODE=true.
cd "$(dirname "$0")" || exit 1
python3 -m lp_terminal.import_env
echo ""
read -r -p "Tekan Enter untuk tutup…" _

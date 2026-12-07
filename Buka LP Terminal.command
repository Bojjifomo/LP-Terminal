#!/bin/bash
# Double-click di Finder: jalankan LP Terminal (Elysium · RH · Solana DLMM) di port 8899.
# Terpisah total dari DLMM Terminal (8891), RH Terminal (8892), dan Elysium Terminal (8893).
cd "$(dirname "$0")" || exit 1
echo "Folder: $(pwd)"
if command -v git >/dev/null 2>&1 && [ -d .git ]; then
  BR=$(git rev-parse --abbrev-ref HEAD 2>/dev/null)
  if git fetch -q origin "$BR" 2>/dev/null && git merge -q --ff-only FETCH_HEAD 2>/dev/null; then
    echo "Update: $(git log -1 --format='%h %cs') (branch $BR)"
  else
    echo "⚠ Update otomatis dilewati. Jalan pakai versi $(git log -1 --format='%h %cs') ($BR)."
  fi
fi
if [ ! -f .env ]; then
  cp .env.example .env
  chmod 600 .env
  open -e .env
  echo ".env dibuat dan dibuka. Isi wallet/key chain yang mau dipakai, save (Cmd+S), lalu tekan Enter."
  read -r _
fi
if command -v node >/dev/null 2>&1 && [ ! -d lp_terminal/executors/evm/node_modules/ethers ]; then
  echo "Install ethers untuk EVM executor (sekali aja)…"
  (cd lp_terminal/executors/evm && npm install --no-audit --no-fund) || true
fi
PORT=$(grep -E '^LP_WEB_PORT=[0-9]+' .env 2>/dev/null | tail -1 | cut -d= -f2 | tr -d '[:space:]')
PORT=${PORT:-8899}
URL="http://localhost:$PORT"
PID=$(lsof -nP -iTCP:"$PORT" -sTCP:LISTEN -t 2>/dev/null | head -1)
if [ -n "$PID" ]; then
  CMD=$(ps -p "$PID" -o command= 2>/dev/null)
  if echo "$CMD" | grep -q "lp_terminal"; then
    echo "Mengganti server LP Terminal lama (pid $PID)…"
    kill "$PID" 2>/dev/null
    sleep 2
  fi
fi
HOST=$(scutil --get LocalHostName 2>/dev/null || hostname -s)
echo "LP Terminal: $URL  ·  HP (Tailscale): http://$HOST:$PORT"
(sleep 2; open "$URL") &
exec caffeinate -i python3 -m lp_terminal web --host 0.0.0.0 --port "$PORT"

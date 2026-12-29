#!/bin/bash
# Double-click di Finder: jalankan LP Terminal (Elysium · RH · Solana DLMM) di port 8899.
# Terpisah total dari DLMM Terminal (8891), RH Terminal (8892), dan Elysium Terminal (8893).
cd "$(dirname "$0")" || exit 1
echo "Folder: $(pwd)"
export LP_UPDATE_NOTE=""
if command -v git >/dev/null 2>&1 && [ -d .git ]; then
  BR=$(git rev-parse --abbrev-ref HEAD 2>/dev/null)
  if git fetch -q origin "$BR" 2>/dev/null; then
    # npm di Mac suka nulis ulang package-lock.json. File bikinan npm itu bikin git nolak update, jadi dibalikin dulu.
    git diff --name-only HEAD -- ':(glob)**/package-lock.json' 2>/dev/null | while IFS= read -r f; do git checkout -q HEAD -- "$f"; done
    WHY=$(LC_ALL=C git merge -q --ff-only FETCH_HEAD 2>&1) || {
      FILES=$(printf '%s\n' "$WHY" | sed -n 's/^	//p' | head -3 | tr '\n' ' ')
      LP_UPDATE_NOTE="Update gagal, ini masih versi lama. ${FILES:+Ada file yang berubah di Mac: $FILES}"
    }
  else
    LP_UPDATE_NOTE="Update gagal: nggak bisa ambil versi terbaru dari GitHub."
  fi
  if [ -z "$LP_UPDATE_NOTE" ]; then
    echo "Update: $(git log -1 --format='%h %cs') (branch $BR)"
  else
    echo "⚠ $LP_UPDATE_NOTE Jalan pakai versi $(git log -1 --format='%h %cs') ($BR)."
    [ -n "$WHY" ] && printf '%s\n' "$WHY"
  fi
fi
if [ ! -f .env ]; then
  cp .env.example .env
  chmod 600 .env
  open -e .env
  echo ".env dibuat dan dibuka. Isi wallet/key chain yang mau dipakai, save (Cmd+S), lalu tekan Enter."
  read -r _
fi
if command -v node >/dev/null 2>&1; then
  for d in lp_terminal/executors/evm; do
    if [ -f "$d/package.json" ] && [ ! -d "$d/node_modules/ethers" ]; then
      echo "Install ethers di $d (sekali aja)…"
      (cd "$d" && npm install --no-audit --no-fund --no-package-lock) || true
    fi
  done
  if [ ! -d "lp_terminal/executors/solana/node_modules/@meteora-ag/dlmm" ] && [ ! -d "dlmm_terminal/executor/node_modules/@meteora-ag/dlmm" ]; then
    echo "Install Meteora DLMM SDK di lp_terminal/executors/solana (sekali aja)…"
    (cd lp_terminal/executors/solana && npm ci --no-audit --no-fund) || true
  fi
  if [ -f "dlmm_pro/executor/package.json" ] && [ ! -d "dlmm_pro/executor/node_modules/@meteora-ag/dlmm-pro-sdk" ]; then
    echo "Install SDK DLMM Pro di dlmm_pro/executor (sekali aja)…"
    (cd dlmm_pro/executor && npm ci --no-audit --no-fund --ignore-scripts) || true
  fi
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

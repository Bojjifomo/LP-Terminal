#!/bin/bash
# Build DLMM-Terminal.zip to send to someone: the dlmm_terminal package and the Solana engine of
# lp_terminal (no data, no .env, no node_modules, no phone scripts), the two launchers and the guide, under DLMM-Terminal/.
#   bash dlmm_terminal/share/build_share.sh [OUT_DIR]      (default: current directory)
set -euo pipefail
HERE="$(cd "$(dirname "$0")" && pwd)"
PKG="$(dirname "$HERE")"
OUT="${1:-$PWD}"
TMP="$(mktemp -d)"
DEST="$TMP/DLMM-Terminal"
mkdir -p "$DEST"
python3 - "$PKG" "$DEST/dlmm_terminal" <<'PY'
import shutil, sys
skip = shutil.ignore_patterns("data", ".env", "node_modules", "__pycache__", "*.pyc", "scriptable", "share", "Buka DLMM Web.command")
shutil.copytree(sys.argv[1], sys.argv[2], ignore=skip)
PY
# The Solana engine it runs on, with the scripts that sign.
mkdir -p "$DEST/lp_terminal/adapters" "$DEST/lp_terminal/executors"
LP="$(dirname "$PKG")/lp_terminal"
cp "$LP/__init__.py" "$DEST/lp_terminal/"
cp "$LP/adapters/__init__.py" "$DEST/lp_terminal/adapters/"
cp "$LP/executors/trace.mjs" "$DEST/lp_terminal/executors/"
python3 - "$LP" "$DEST/lp_terminal" <<'PY'
import shutil, sys
skip = shutil.ignore_patterns("node_modules", "__pycache__", "*.pyc", "tests")
for d in ("adapters/solana", "core", "executors/solana"):
    shutil.copytree(f"{sys.argv[1]}/{d}", f"{sys.argv[2]}/{d}", ignore=skip)
PY
cp "$HERE/Mulai DLMM Terminal.command" "$HERE/Mulai DLMM Terminal.bat" "$HERE/PANDUAN.md" "$DEST/"
[ -f "$HERE/Panduan DLMM Terminal.pdf" ] && cp "$HERE/Panduan DLMM Terminal.pdf" "$DEST/"
chmod +x "$DEST/Mulai DLMM Terminal.command"
# Nothing personal may ship: no key file, no logs.
if find "$DEST" -name '.env' -o -name '*.jsonl' | grep -q .; then echo "refusing: secrets/logs in package" >&2; exit 1; fi
( cd "$TMP" && rm -f "$OUT/DLMM-Terminal.zip" && zip -qr -X "$OUT/DLMM-Terminal.zip" DLMM-Terminal )
rm -rf "$TMP"
echo "$OUT/DLMM-Terminal.zip"

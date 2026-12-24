# ◈ LP Terminal

**1 Repo · 1 Aplikasi · 3 Chain**: **Elysium** (Uniswap v4/v3 + KyberSwap), **Robinhood Chain** (Uniswap v4), dan **Solana** (Meteora DLMM + Jupiter).

Dirancang terpisah dari terminal lama (port default `8899`, data terisolasi di `data/<chain>/`, key terpisah di `.env`), sehingga update fitur baru (auto rules, UI/UX, filter, review, swap) otomatis langsung tersedia di ketiga chain sekaligus.

## Arsitektur

```text
lp_terminal/
├── core/                  # 1 Core bareng untuk semua chain
│   ├── auto.py            # TP, SL, Trailing Stop, Breakeven Stop, Re-entry, Bid-Ask Flip
│   ├── chains.py          # Registry kontrak, RPC, explorer & kapabilitas tiap chain
│   ├── feed.py            # 📡 Popup aktivitas live multi-chain
│   ├── filters.py         # Entry Check (OPEN / CAREFUL / WAIT / SKIP) + risk sizing
│   ├── journal.py         # 📊 Review & Journal multi-chain + Export CSV
│   ├── narrative.py       # 🔎 Riset narasi via Claude Code CLI (cache 6 jam)
│   ├── notify.py          # Alert Telegram
│   ├── settings.py        # Settings overlay per chain + preset (balanced / strict)
│   └── tight.py           # 🎯 Tight Range screener & math (EVM)
├── adapters/
│   ├── base.py            # BaseAdapter + PING ranking + clone detection + Node runner
│   ├── evm/               # 1 Adapter EVM untuk Elysium & RH (DexScreener + RPC + KyberSwap)
│   └── solana/            # Adapter Solana (Meteora DLMM + Jupiter → USDC + Helius RPC)
├── executors/
│   ├── evm/               # Node.js EVM executors (open, tight, close, reenter, swap, cleanup)
│   └── solana/            # Node.js Solana executor (Jupiter → USDC + Meteora DLMM)
└── web/                   # 1 Web UI responsif (Desktop + iPhone bottom nav)
```

## Cara Menjalankan (Mac / Linux)

1. Copy `.env.example` ke `.env`, isi wallet/key hanya untuk chain yang mau dipakai (default `LP_PRACTICE_MODE=true` = simulasi aman):
   ```bash
   cp .env.example .env
   ```
2. Jalankan server web di port `8899` (atau double-click `Buka LP Terminal.command` di Mac):
   ```bash
   python3 -m lp_terminal web
   ```
3. Buka `http://localhost:8899` (atau lewat Tailscale dari HP: `http://<nama-mac>:8899`).

## Shortcut Keyboard
- `1` / `2` / `3` / `4` — Switch chain (`ALL` / `Elysium` / `RH` / `Solana`)
- `/` — Fokus kotak pencarian pool
- `Esc` — Tutup modal

## Testing
```bash
python3 -m unittest discover -s lp_terminal/tests -v
```

## Backlog: kalau ada error

Klik **Backlog** di bar atas, tulis apa yang salah kalau perlu, lalu **Salin laporan** dan kirim ke Claude. Laporannya berisi aksi hari itu, waktu tiap langkah, output executor, hash transaksi, dan penyebab error yang di layar cuma muncul sebagai "Execution outcome unknown".

Catatan disimpan di `data/backlog-YYYY-MM-DD.json` dan dihapus otomatis jam 00:00 (atau saat server dinyalakan lagi). Private key, API key, dan PIN disembunyikan. Alamat wallet dan jumlah transaksi tetap ada.

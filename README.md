# ◈ LP Terminal

**1 Repo · 1 Aplikasi · 6 Chain**: **Elysium** (Uniswap v4/v3 + KyberSwap), **Robinhood Chain** (Uniswap v4), **Solana** (Meteora DLMM + Jupiter), **BNB Chain** (PancakeSwap/Uniswap v3+v4), **Ink** (Uniswap v4/v3, Aerodrome/Velodrome Slipstream + KyberSwap), dan **X Layer** (Uniswap v4/v3).

Dirancang terpisah dari terminal lama (port default `8899`, data terisolasi di `data/<chain>/`, key terpisah di `.env`), sehingga update fitur baru (auto rules, UI/UX, filter, review, swap) otomatis langsung tersedia di semua chain sekaligus.

## Arsitektur

```text
lp_terminal/
├── core/                  # 1 Core bareng untuk semua chain
│   ├── auto.py            # TP, SL, Trailing Stop, Breakeven Stop, Re-entry, Bid-Ask Flip
│   ├── chains.py          # Registry kontrak, RPC, explorer & kapabilitas tiap chain
│   ├── feed.py            # 📡 Popup aktivitas live multi-chain
│   ├── filters.py         # Entry Check (OPEN / CAREFUL / WAIT / SKIP) + risk sizing
│   ├── journal.py         # 📊 Review & Journal multi-chain + Export CSV
│   ├── narrative.py       # 🔎 Fakta token dari DexScreener + Google News, tanpa AI (cache 6 jam)
│   ├── notify.py          # Alert Telegram
│   ├── settings.py        # Settings overlay per chain + preset (balanced / strict)
│   └── tight.py           # 🎯 Tight Range screener & math (EVM)
├── adapters/
│   ├── base.py            # BaseAdapter + PING ranking + clone detection + Node runner
│   ├── evm/               # 1 Adapter EVM untuk Elysium & RH (DexScreener + RPC + KyberSwap)
│   └── solana/            # Adapter Solana (Meteora DLMM + Jupiter → USDC + Helius RPC)
├── executors/
│   ├── evm/               # Node.js EVM executors (open, tight, close, reenter, swap, cleanup)
│   └── solana/            # Node.js Solana executor (Meteora DLMM + Jupiter → SOL)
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
- `1` / `2` / `3` / `4` / `5` / `6` — Switch chain (`Elysium` / `RH` / `Solana` / `BNB` / `Ink` / `X Layer`)
- `/` — Fokus kotak pencarian pool
- `Esc` — Tutup modal

## Testing
```bash
python3 -m unittest discover -s lp_terminal/tests -v
```

## Ink

Isi `INK_WALLET` dan `INK_PRIVATE_KEY` di `.env`, lalu restart. `INK_RPC_URL` boleh kosong (pakai RPC publik).

- Pool dibayar pakai USDT0, USDC, USDG, WETH, atau ETH. Sisain ETH sedikit buat gas (0.0003 ETH nggak pernah dipakai buat LP).
- Swap, cleanup, dan close + swap selalu jadi USDC. Re-entry tetap pakai token bayar pool-nya, karena langsung dibuka lagi.
- Fee pool dibaca dari chain, jadi pool 0% tetap tampil 0%. Pool v4 yang hook-nya ikut campur waktu LP masuk atau keluar diblokir.
- Reward gauge (AERO/VELO) belum didukung: posisi dapat fee swap biasa, dan NFT yang lagi di-stake di gauge nggak kebaca.
- Widget iPhone baca doang: `ink_terminal/scriptable/` (cara pasang ada di README-nya).

## X Layer

Isi `XLAYER_WALLET` dan `XLAYER_PRIVATE_KEY` di `.env`, lalu restart. `XLAYER_RPC_URL` boleh kosong. Mesinnya sama dengan Ink (`ink_terminal/`), datanya terpisah di `data/xlayer/`.

- Pool dibayar pakai USDT0, USDC, USDG, WOKB, atau OKB. Gas pakai OKB: 0.002 OKB selalu disisain dan nggak dipakai buat LP.
- Swap, cleanup, dan close + swap jadi USDT0, langsung lewat router Uniswap (KyberSwap nggak ada di X Layer). Koin yang nggak punya pool Uniswap nggak bisa dijual dari sini.
- Pool launchpad yang fee LP-nya 0% ditandai SKIP, dan yang hook-nya ikut campur waktu LP masuk atau keluar diblokir.
- Daftar pool cuma dari GeckoTerminal, karena DexScreener nggak punya data X Layer. Kalau GeckoTerminal lagi ngebatasin, daftar terakhir yang tetap tampil.

## DLMM Pro (cuma pantau)

Tab **DLMM Pro** cuma muncul di chain Solana dan terpisah dari Solana biasa: slot wallet, cache, dan race paper-nya sendiri. Isi `DLMM_PRO_WALLET` (alamat, bukan private key) di `.env`. `DLMM_PRO_PRIVATE_KEY` baru disiapin dan belum dibaca kode mana pun.

- **Pool**: daftar pool, filter, dan perbandingan dengan pool DLMM biasa untuk koin yang sama.
- **Wallet**: wallet publik yang pernah main di DLMM Pro, posisi yang lagi mereka buka, cara main tiap wallet, dan analitik gabungannya. Baru mulai ngambil data setelah tab-nya dibuka pertama kali. Isinya di `data/dlmm_pro/wallets.db`, aman dihapus (favorit ikut hilang). Daftarnya dari direktori publik `damir1233212/dlmm-pro-wallets` ditambah wallet baru dari chain.
- **Portfolio**: posisi, fee, dan PnL dari API Meteora, termasuk yang dibuka lewat web Meteora.
- **Arena**: race paper yang jalan bareng di DLMM Pro dan DLMM biasa dengan modal, range, batas waktu, dan stop loss yang sama.
- **Simulasi buka posisi** nanya ke chain tanpa private key. Nggak ada transaksi yang ditandatangani atau dikirim.

## Backlog: kalau ada error

Klik **Backlog** di bar atas, tulis apa yang salah kalau perlu, lalu **Salin laporan** dan kirim ke Claude. Laporannya berisi aksi hari itu, waktu tiap langkah, output executor, hash transaksi, dan penyebab error yang di layar cuma muncul sebagai "Execution outcome unknown".

Catatan disimpan di `data/backlog-YYYY-MM-DD.json` dan dihapus otomatis jam 00:00 (atau saat server dinyalakan lagi). Private key, API key, dan PIN disembunyikan. Alamat wallet dan jumlah transaksi tetap ada.

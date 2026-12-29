# Ink di iPhone / iPad (Scriptable): Portfolio, baca doang

**Ink Portfolio** nampilin posisi LP wallet lu di Ink, mirip Elysium Portfolio dan RH Portfolio. Nggak ada private key di HP dan nggak ada tombol transaksi. Datanya langsung dari RPC publik Ink, jadi jalan walau Mac mati.

## Pasang

1. Install **Scriptable** dari App Store.
2. Buka `Ink Portfolio.js` di folder ini (di GitHub: tombol **Raw**), select all, copy.
3. Scriptable: **+** → paste → tap judul di atas → kasih nama **Ink Portfolio**.
4. Jalanin sekali (▶). Dia nanya **alamat wallet** (0x…, alamat publik) dan nyimpen di Keychain HP. **Jangan isi private key.**
5. Home Screen → tahan → **+** → Scriptable → pilih ukuran → tap widget → **Script**: Ink Portfolio. Parameter boleh kosong, atau isi alamat lain buat widget kedua.

## Angkanya

- **Posisi**: Uniswap v4 dan v3, Aerodrome, Velodrome. Satu baris = satu pool, sama dengan tab Portfolio Ink di terminal.
- **Net worth** = nilai LP + fee belum claim + USDC/USDT0/USDG nganggur + ETH/WETH + sisa token dari posisi yang pernah kebaca di HP ini ("shitters").
- **Deposit** = isi posisi di block waktu dibuka, dibaca dari chain. **PnL** = nilai + fee belum claim − deposit. Fee yang udah di-claim nggak ikut, jadi PnL di terminal bisa lebih tinggi abis claim.
- NFT Aerodrome/Velodrome yang lagi di-stake di gauge nggak kebaca, sama kayak di terminal.
- `--` artinya belum kebaca atau nggak bisa dipastiin, bukan nol.
- **Belum lengkap**: ada posisi yang gagal dibaca, total bisa kurang. Alasannya ada di app.
- **STALE**: RPC Ink nggak kejawab, yang tampil angka terakhir jam segitu.

## Profit

Di app, tekan **📊 Profit**. Pertama kali dia baca semua transaksi wallet lu di Ink (±10 detik buat 100-an transaksi), abis itu cuma yang baru.

- **Udah jadi** = trade yang udah selesai: LP ditutup dan tokennya udah dijual. **Masih jalan** = uang yang masih di LP, dihitung pakai nilai sekarang.
- Dihitung dari uang yang beneran keluar dan balik ke wallet, jadi fee (termasuk yang udah di-claim), rugi harga, slippage swap, dan gas udah masuk semua. Setor dan tarik uang nggak dihitung profit.
- Bisa dilihat 7 hari, 30 hari, atau semua: win rate, per hari, per koin, dan riwayat tiap trade. Tap satu trade buat rinciannya.
- Re-entry dihitung trade baru. Buka-tutup yang hasilnya nyaris nol masuk **impas**, bukan rugi.
- ETH pakai harga waktu transaksinya.
- Abis dibuka sekali di app, widget **large** nampilin profit 7 hari terakhir.

iOS yang nentuin kapan widget refresh, biasanya tiap 10–15 menit. Buka di app (⟳) buat yang paling baru. Waktu pertama kali dibuka lebih lama karena nyari NFT dan deposit; abis itu disimpan di HP.

## Tes

```bash
node ink_terminal/scriptable/tests/test_scriptable.mjs
```

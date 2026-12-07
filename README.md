# LP Terminal (Elysium Terminal)

Standalone repository for **Elysium Terminal** — Uniswap v3/v4 LP Terminal on Elysium (chain ID `99901`), extracted from the latest revision of `Bojjifomo/Capstone1` (`eb53229`, 2026-12-04: Tight tab, trailing/breakeven stop, direct USDC swap via KyberSwap).

## Quick Start

1. **Setup `.env`**
   ```bash
   cp elysium_terminal/.env.example elysium_terminal/.env
   chmod 600 elysium_terminal/.env
   ```
   Fill in `ELYSIUM_PRIVATE_KEY` (and optional `ELYSIUM_WEB_PIN`, `ELYSIUM_WEB_PORT`, `ELYSIUM_PRACTICE_MODE`).

2. **Install Node executor dependencies** (once, required for signing/sending transactions)
   ```bash
   cd elysium_terminal/executor && npm install
   ```

3. **Run the web terminal**
   ```bash
   python3 -m elysium_terminal web --host 0.0.0.0 --port 8893
   ```
   Or on macOS, double-click `elysium_terminal/Buka Elysium Terminal.command`.

## Documentation

- Full feature & setup guide: [`elysium_terminal/README.md`](elysium_terminal/README.md)
- Mac + iPhone (Tailscale) guide: [`elysium_terminal/PANDUAN_MAC_HP.md`](elysium_terminal/PANDUAN_MAC_HP.md)
- iPhone Scriptable read-only widgets: [`elysium_terminal/scriptable/README.md`](elysium_terminal/scriptable/README.md)

## Running Tests

```bash
python3 -m unittest discover -s elysium_terminal/tests -v
```

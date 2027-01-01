# TASKS.md: what LP Terminal needs next

Ready to hand to an agent, one at a time. Rules: `AGENTS.md` for safety, `DESIGN.md` for the look.
These tasks are display only. None of them changes what is signed, a limit or a default.

**Done means, for every task:** the Python tests and all `lp_terminal/tests/check_*_layout.py` pass, `?v=` is raised for each changed JS and CSS file, `CODEBASE_MAP.md` is right, and there are screenshots at 390 and 1280 px.

## Done
- [x] Catatan: profit as bins, calendar, result without the best coin
- [x] PnL alert that only tells, per position
- [x] Posisi, Catatan and Atur in the new look, and its colours and type on every other screen

## Next, in this order

### 1. One position on the phone (`frontend`)
The screen behind a tap on a position card still opens with wallet loading, chain totals and filters before the position.
- Show that position first: slab with its PnL, large range bins with the distance to both limits, fee against IL, then the actions.
- Put the wallet field, the filters and the rest under "Lainnya".
- Files: `web/app.js` (`renderPortfolio`), `web/phone.js` (`go`), `web/skin.css`
- Check: PnL and the close button are on the first 844 px. A tap on the home card still ends at the same single confirmation.

### 2. Pool list on the phone (`frontend`)
Six facts per pool have the same weight.
- Lead with the entry check and the fee per day. Move the rest to one quiet line.
- Keep search, chain and time range above the list in at most 200 px.
- Files: `web/app.js` (`renderPools`), `web/phone.css`, `web/skin.css`
- Check: three pools are visible on the first 844 px. SKIP and WAIT stay readable without colour.

### 3. The open form shows its ladder as bins (`frontend`)
The slices are a table. Draw them as bins under the price, as high as their amount, and redraw when a field changes.
- Files: `web/app.js` (zap form), `web/range_bench.js`
- Check: `check_open_layout.py` and `check_range_layout.py`. The amounts come from the plan the server returns, never from a second calculation in the browser.

### 4. Desktop Portfolio with less noise (`ui-architect`, then `frontend`)
Each row has up to seven buttons and seven selects.
- Keep Close+swap, Claim and Atur in the row. The rest goes behind one button, the selects into Atur.
- Files: `web/app.js` (`autoCell`, rows of `renderPortfolio`)
- Check: every action of today can still be reached, and `check_stop_layout.py` passes.

### 5. Positions on the lock screen (`architect` first)
Total value, PnL and the position that needs a look, read only, for Scriptable.
- The Ink terminal has a widget that works as an example: `ink_terminal/scriptable/`.
- Decide first how the phone reaches the Mac (Tailscale, PIN) without putting a secret in the script.

## Not now
- Overbought and oversold alerts, and buying at a Supertrend line: tested on 99 tokens over 30 days, no better than a random entry.
- Limit orders as a strategy: no setup stayed profitable on older data.

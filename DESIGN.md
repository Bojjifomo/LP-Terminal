# DESIGN.md: the look of LP Terminal

Read this before touching anything in `lp_terminal/web/`. Everything lives in `lp_terminal/web/skin.css`, which is loaded last.

## The idea

**Liquidity bins.** LP Terminal is about liquidity in bins, so bins are its signature. They always carry data, never decoration.

| Where | What the bins say | Code |
| --- | --- | --- |
| Profit curve | One bin per day: the total so far, up or down from zero. Striped = estimate from older history | `pnl_calendar.js` `bins()`, `draw()` |
| Range of a position | Lime = the quote coin, below the price. Grey-green = the token, above it. White line = the price. Flat = outside the range | `phone.js` `bar()`, `app.js` `rangeStrip()` |
| Mark | Five bins, in the header, on the slabs and as the app icon | `icon.svg`, `.sk-mark` |

**The slab.** Each main screen has at most one block of solid colour with its one most important number on it in black. Lime = profit, coral = loss, pale = zero or unknown. Nothing else on the screen may be that loud.

**A solid block means "chosen".** The active tab, filter and chain are filled. A frame or a glow never means chosen.

## Whom to learn from

Take the structure, not the look: the bins, the slab and the colours stay ours.

- **Phone: Robinhood, Cash App.** One large number, its curve right under it, and one block of solid colour that is recognised in a second.
- **Desktop: Hyperliquid.** Dense but calm. Numbers line up, colour only for gain, loss and actions.
- **Movement, later: Family.** A card grows into its own detail screen, 150-220 ms, off with `prefers-reduced-motion`.

## Colours

Use the `--sk-*` tokens. Do not write new hex values.

| Token | Use |
| --- | --- |
| `--sk-bg` `--sk-card` `--sk-well` | Ink black page, card, field inside a card |
| `--sk-ink` `--sk-mut` | Text, quieter text |
| `--sk-lime` / `--sk-up` | Profit, the quote coin, the main button |
| `--sk-coral` / `--sk-down` | Loss, closing, the button that sends a real transaction |
| `--sk-warn` | Something needs a look |
| `--accent` | The colour of the chain. It keeps the owner from acting on the wrong chain, so never replace it |

Neutrals are black with a trace of green. No blue-grey, no gradients, no glow.

## Type

Archivo only (`fonts/`, one variable file, also served offline). Numbers on a slab: weight 850, `font-stretch: 122%`. Titles: weight 800, stretch 112-115%. Text: normal width. Columns of numbers in tables: `--mono`.

## Rules that are checked

- Contrast 4.5:1, touch targets 44 px, nothing wider than the screen at 390 and 1280 px. `lp_terminal/tests/check_*_layout.py` measures all three.
- Two positions fit on the first phone screen, and what needs the owner comes first.
- A plus or minus stands with every gain and loss. Colour alone never says it.
- What is chosen changes at once, without a colour transition.

## Rules for the words

Casual Indonesian (lo/gue), short, no hype. A warning is shown once, where it matters. It never adds a second confirmation: the live-money dialog is the only one. An estimate is called an estimate.

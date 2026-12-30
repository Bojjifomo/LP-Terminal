# CODEBASE_MAP — `Bojjifomo/LP-Terminal`

> Generated via `/office-map` on 2026-12-15 01:46 UTC · **176 files** (65,957 lines).  
> Unified 5-Chain LP Execution Terminal (Elysium · Robinhood Chain · Solana DLMM · BNB Chain · Ink, port 8899).  
> **Minimal-Context Rule**: Read this map first and open ONLY the 1–5 target files needed.

## `(root)`

| File | Lines | Purpose | Primary Exports / Symbols |
| :--- | ---: | :--- | :--- |
| `README.md` | 51 | ◈ LP Terminal | – |

## `dlmm_terminal`

| File | Lines | Purpose | Primary Exports / Symbols |
| :--- | ---: | :--- | :--- |
| `dlmm_terminal/PANDUAN_MAC_HP.md` | 186 | DLMM Web di Mac mini + MacBook + HP — Panduan Setup | – |
| `dlmm_terminal/README.md` | 321 | DLMM Terminal: filter entry + auto exit (Solana LP) | – |
| `dlmm_terminal/__init__.py` | 4 | DLMM terminal: entry filter + exit monitor for SOL-quoted Meteora DLMM pools. | – |
| `dlmm_terminal/__main__.py` | 3 | – | – |
| `dlmm_terminal/activity.py` | 53 | Fee activity over the last 24h, from hourly history: catches "dead, then suddenly alive" | `features`, `revived`, `describe` |
| `dlmm_terminal/benchmark.py` | 236 | Benchmark wallet: what kind of pools a proven LP wallet enters, and does a live pool look like that. | `group_entries`, `entry_features`, `build`, `profile`, `bands_for`, `match`, `candidate_dims` |
| `dlmm_terminal/blast.py` | 218 | Top-N pool blast: one Telegram message every N minutes, laid out like the | `vol_mcap_fit`, `dex_5m`, `token_stats`, `row`, `top`, `ago`, `layer2`, `filter_text` |
| `dlmm_terminal/cli.py` | 862 | DLMM terminal CLI. | `env_files`, `load_env`, `env_report`, `load_config`, `read_rows`, `notify`, `candles_1h` |
| `dlmm_terminal/install_signal.sh` | 130 | bin/sh | – |
| `dlmm_terminal/web.py` | 515 | DLMM terminal, web version: Meteora DLMM SOL pools with the spec v1 entry check, | `ping_rows`, `prefs_load`, `prefs_set`, `watchlist` |
| `dlmm_terminal/scriptable/DLMM Rules.js` | 1006 | icon-color: deep-purple; icon-glyph: filter; | `tieQuotient`, `pyFixed`, `makeConfig`, `getPath`, `setPath`, `applySettings`, `cleanSetting`, `settingsScreen` |
| `dlmm_terminal/scriptable/MET Pool.js` | 4145 | Variables used by Scriptable. | `readSettings`, `writeSettings`, `normStrategy`, `reloadConfig`, `specLog`, `specLogRows`, `fmtSol`, `fmtUsd` |
| `dlmm_terminal/scriptable/MET Portfolio.js` | 4492 | Variables used by Scriptable. | `readSettings`, `writeSettings`, `exitFrom`, `reloadSettings`, `pingRanks`, `exitStatePath`, `loadExitState`, `saveExitState` |
| `dlmm_terminal/scriptable/MET Secrets.example.js` | 129 | ============================================================================ | – |
| `dlmm_terminal/scriptable/PANDUAN_IPHONE.md` | 172 | DLMM Terminal di iPhone — Panduan Install | – |
| `dlmm_terminal/scriptable/build_iphone_pack.sh` | 26 | bin/bash | – |
| `dlmm_terminal/scriptable/stamp_rules.py` | 43 | Stamp dlmm_terminal/config.json and data/benchmark.json into "DLMM Rules.js". | `strip_notes`, `stamp`, `main` |
| `dlmm_terminal/scriptable/test_rules.mjs` | 44 | MET Portfolio's exit rules, run outside Scriptable: node dlmm_terminal/scriptable/test_rules.mjs | – |
| `dlmm_terminal/scriptable/tests/harness_pool.mjs` | 85 | Runs "MET Pool.js" (app mode) in Node against the live Meteora API, with Scriptable's UI classes stubbed, | – |
| `dlmm_terminal/scriptable/tests/make_golden.py` | 125 | Record what the Python terminal says about a fixed set of pools, so the JavaScript twin in | `strip_notes`, `main` |
| `dlmm_terminal/scriptable/tests/test_dlmm_rules.mjs` | 157 | "DLMM Rules" (phone) against Python's own answers. Run: node dlmm_terminal/scriptable/tests/test_dlmm_rules.mj | `check`, `same` |
| `dlmm_terminal/share/PANDUAN.md` | 128 | DLMM Terminal — Panduan Mulai | – |
| `dlmm_terminal/share/build_share.sh` | 36 | bin/bash | – |
| `dlmm_terminal/tests/__init__.py` | 0 | – | – |
| `dlmm_terminal/tests/test_auto_exit.py` | 84 | – | `AutoExitTest` |
| `dlmm_terminal/tests/test_benchmark.py` | 237 | – | `pos`, `BenchmarkTests`, `BlastTests`, `RevivalTests`, `GmgnFilterTests` |
| `dlmm_terminal/tests/test_dlmm_terminal.py` | 212 | – | `snap`, `candles`, `FilterTests`, `tick`, `ExitTests`, `EnvTests`, `WebVerdictTests` |
| `dlmm_terminal/tests/test_settings.py` | 45 | – | `SettingsTest` |
| `dlmm_terminal/web/app.js` | 1077 | DLMM Web: pools + spec v1 entry check + detail/chart + portfolio exits. | `showFatal`, `loadTokenPools`, `nice`, `spark`, `getJson`, `loadPools`, `loadPing`, `loadWatch` |
| `dlmm_terminal/web/index.html` | 144 | – | – |
| `dlmm_terminal/web/style.css` | 287 | – | – |

## `elysium_terminal`

| File | Lines | Purpose | Primary Exports / Symbols |
| :--- | ---: | :--- | :--- |
| `elysium_terminal/PANDUAN_MAC_HP.md` | 162 | Elysium Terminal di Mac mini + iPhone + MacBook | – |
| `elysium_terminal/README.md` | 293 | Elysium Terminal: buka posisi + liat portfolio di Elysium | – |
| `elysium_terminal/__init__.py` | 1 | Elysium Terminal: LP on Elysium (chain 99901) — Uniswap v4 and Uniswap v3 (ElysiumSwap + official Uniswap). | – |
| `elysium_terminal/__main__.py` | 3 | – | – |
| `elysium_terminal/cli.py` | 246 | Elysium Terminal CLI. | `env_files`, `load_env`, `practice_mode`, `env_report`, `load_config`, `append`, `notify`, `make_index` |
| `elysium_terminal/settings.py` | 187 | Settings you change from the web (⚙): a flat overlay on config.json in data/settings.json. | `get_path`, `set_path`, `load`, `apply`, `clean`, `save`, `reset`, `form` |
| `elysium_terminal/web.py` | 573 | Elysium Terminal, web version: Uniswap v4 and v3 pools on Elysium with the entry check, PING, | `code_version`, `prefs_set`, `watchlist`, `watch_set`, `pool_rows`, `blast_text`, `portfolio_of`, `depth_of` |
| `elysium_terminal/scriptable/Elysium Pool.js` | 717 | Variables used by Scriptable. | `keccakBytes`, `poolIdOf`, `httpJson`, `rpc`, `multicall`, `getLogs`, `tokenMeta`, `decodeString` |
| `elysium_terminal/scriptable/Elysium Portfolio.js` | 920 | Variables used by Scriptable. | `keccakBytes`, `poolIdOf`, `httpJson`, `rpc`, `multicall`, `getLogs`, `tokenMeta`, `decodeString` |
| `elysium_terminal/scriptable/README.md` | 64 | Elysium di iPhone (Scriptable): Pool + Portfolio, baca doang | – |
| `elysium_terminal/scriptable/build.mjs` | 26 | Builds the two Scriptable files from src/: the shared core goes into each one, so a phone | – |
| `elysium_terminal/scriptable/src/core.js` | 276 | ============================== CORE (shared) ============================== | `keccakBytes`, `poolIdOf`, `httpJson`, `rpc`, `multicall`, `getLogs`, `tokenMeta`, `decodeString` |
| `elysium_terminal/scriptable/src/pool.js` | 442 | Variables used by Scriptable. | `scan`, `seedFromDexScreener`, `resolveKeys`, `dexPairs`, `buildRows`, `markClones`, `evaluate`, `sortRows` |
| `elysium_terminal/scriptable/src/portfolio.js` | 645 | Variables used by Scriptable. | `amounts`, `singleSidedQuote`, `heldIds`, `readPositions`, `poolStates`, `unclaimed`, `balances`, `load` |
| `elysium_terminal/scriptable/tests/shim.mjs` | 146 | Just enough of Scriptable's API to run the two scripts under Node: widgets are recorded as a | `makeEnv`, `runScript`, `widgetHtml`, `tableText` |
| `elysium_terminal/scriptable/tests/test_scriptable.mjs` | 164 | Offline checks for the two Scriptable scripts (no network): built files are current, the | `slice` |
| `elysium_terminal/tests/__init__.py` | 0 | – | – |
| `elysium_terminal/tests/test_auto.py` | 303 | Offline tests: positions stay separate, and the auto rules do what they say. No RPC, no wallet. | `nft`, `row`, `Grouping`, `Depth`, `Decide`, `Runner` |
| `elysium_terminal/tests/test_elysium_terminal.py` | 457 | Offline tests: no network. python3 -m unittest elysium_terminal.tests.test_elysium_terminal | `row`, `Selectors`, `Fees`, `ChainMath`, `Ladder`, `Verdict`, `QuoteUniverse`, `Clones` |
| `elysium_terminal/tests/test_tight.py` | 209 | Offline tests for tight-range math and pair signals. No RPC, no wallet, no broadcast. | `TickWidth`, `YieldUnits`, `Hysteresis`, `Review` |
| `elysium_terminal/tests/test_upgrades.py` | 286 | Offline tests for the features from DLMM Flip Terminal and LP Web: flip, journal/review, LP tape, | `row`, `FlipDecide`, `FlipRunner`, `Journal`, `LpTape`, `Feed`, `Narrative`, `ActivityLog` |
| `elysium_terminal/web/app.js` | 1735 | Elysium Terminal web: Uniswap v4 + v3 on Elysium. Entry check, PING, watchlist, ladder zap, portfolio. | `showFatal`, `nice`, `spark`, `getJson`, `loadPools`, `runSearch`, `loadWatch`, `toggleWatch` |
| `elysium_terminal/web/index.html` | 168 | – | – |
| `elysium_terminal/web/style.css` | 428 | – | – |

## `lp_terminal`

| File | Lines | Purpose | Primary Exports / Symbols |
| :--- | ---: | :--- | :--- |
| `lp_terminal/__init__.py` | 2 | LP Terminal — Unified Multi-Chain LP Terminal (Elysium · Robinhood Chain · Solana DLMM). | – |
| `lp_terminal/__main__.py` | 4 | – | – |
| `lp_terminal/cli.py` | 88 | CLI entrypoint for LP Terminal (`python3 -m lp_terminal web`). | `load_env`, `practice_mode`, `load_chain_config`, `main` |
| `lp_terminal/engines.py` | 1884 | Real on-chain engine bridges for Elysium, Robinhood Chain, and Solana DLMM. | `ensure_elysium`, `ensure_rh`, `record_rh_flip`, `normalize_rh_portfolio`, `ladder_plan`, `execute_elysium`, `execute_rh`, `ensure_solana` |
| `lp_terminal/import_env.py` | 182 | Import existing .env files from elysium_terminal, rh_terminal, and dlmm_terminal into LP-Terminal. | `parse_env`, `find_sources`, `build_merged`, `import_all`, `main` |
| `lp_terminal/web.py` | 1857 | Unified Multi-Chain Web Server for LP Terminal (Elysium · Robinhood Chain · Solana DLMM). | `init_runtime`, `get_watchlist`, `toggle_watchlist`, `is_allowed_address`, `get_pools`, `get_portfolio`, `get_overview`, `run_trade_action` |
| `lp_terminal/adapters/__init__.py` | 1 | Chain adapters for LP Terminal (EVM: Elysium + RH; Solana: Meteora DLMM). | – |
| `lp_terminal/adapters/base.py` | 233 | Common helpers and abstract interface for every chain adapter. | `ssl_context`, `http_json`, `rank_ping`, `ping_payload`, `mark_clones`, `run_node`, `BaseAdapter` |
| `lp_terminal/adapters/evm/__init__.py` | 1 | EVM adapter package (shared by Elysium & Robinhood Chain). | – |
| `lp_terminal/adapters/evm/adapter.py` | 355 | Shared EVM Adapter for Elysium (99901) and Robinhood Chain (4663). | `EvmAdapter` |
| `lp_terminal/adapters/evm/keccak.py` | 61 | Keccak-256 (the Ethereum hash) in pure Python (copied from rh_wallet_finder). | `keccak256`, `selector`, `topic` |
| `lp_terminal/adapters/evm/kyber.py` | 36 | KyberSwap aggregator quotes for EVM chains (e.g. Elysium -> USDC). | `quote` |
| `lp_terminal/adapters/elysium/__init__.py` | 8 | Elysium package. Code here, saved data stays in `elysium_terminal/data`. | `HOME`, `DATA` |
| `lp_terminal/adapters/elysium/activity.py` | 460 | On-chain swap index for Elysium: Uniswap v4 (PoolManager) and Uniswap v3 (both factories). | `lp_fee_v4`, `lp_fee_v3`, `Index` |
| `lp_terminal/adapters/elysium/auto.py` | 494 | Auto rules per position: take profit, stop loss, and what to do when the price leaves the range. | `clean_global`, `clean_rule`, `is_empty`, `next_to_price`, `decide`, `Store`, `run_once` |
| `lp_terminal/adapters/elysium/chain.py` | 643 | Elysium mainnet (99901) reads: JSON-RPC with fallback, Multicall3, v3 and v4 helpers. | `urlopen`, `get_json`, `RpcError`, `rpc_urls`, `alchemy_daily_cap`, `budget_view`, `rpc_urls`, `rpc` |
| `lp_terminal/adapters/elysium/depth.py` | 110 | Liquidity depth of one pool around a range: how much liquidity sits at each price. | `window`, `segments`, `read` |
| `lp_terminal/adapters/elysium/engine.py` | 704 | Pool table, positions, depth, trades, auto rules and leftovers of Elysium, for LP Terminal and the old Elysium page. | `boot`, `use`, `pool_rows`, `portfolio_of`, `run_trade`, `do_exit`, `do_reentry`, `do_flip`, `cleanup_list` |
| `lp_terminal/adapters/elysium/feed.py` | 116 | 📡 Aktivitas: what the executor is doing right now, step by step, for the panel in the corner. | `configure`, `clear`, `start`, `step`, `finish`, `recent` |
| `lp_terminal/adapters/elysium/groups.py` | 117 | Which position NFTs belong together, so two opens in the same pool stay two rows. | `tag_of`, `load`, `register`, `prune`, `group_positions` |
| `lp_terminal/adapters/elysium/journal.py` | 143 | 📊 Jurnal + Review: what each position you closed made, and which entry rules it went against. | `load`, `record`, `chains`, `review`, `to_csv` |
| `lp_terminal/adapters/elysium/kyber.py` | 34 | KyberSwap aggregator quotes for the 🔁 Swap window (read only; the sale itself runs in executor/swap.mjs). | `quote` |
| `lp_terminal/adapters/elysium/lptape.py` | 175 | LP tape (from LP Web): who added or pulled liquidity in a pool lately, how much, and where. | `amounts`, `decode`, `Tape` |
| `lp_terminal/adapters/elysium/market.py` | 86 | DexScreener on chain id `elysium`: TVL, mcap, icons. Free, no key. | `pairs`, `search` |
| `lp_terminal/adapters/elysium/narrative.py` | 200 | 🔎 Narasi: research what a token's story is, who is talking about it, and its red flags, before you open a posi | `token_info`, `prompt`, `ProviderError`, `find_claude`, `ask_claude_code`, `cached`, `research` |
| `lp_terminal/adapters/elysium/node.py` | 83 | Bridge to the Node executor (ethers), which holds the key and signs. | `ready`, `run`, `key_configured`, `trade_wallet`, `ladder_args` |
| `lp_terminal/adapters/elysium/pools.py` | 429 | Pool table: chain index + DexScreener + token metadata, one row per pool, plus PING. | `quote_mode`, `quote_ok`, `mark_clones`, `Book` |
| `lp_terminal/adapters/elysium/portfolio.py` | 459 | A wallet's v3 and v4 LP positions on Elysium, one row per thing you opened, from chain. | `amounts`, `single_sided_quote`, `ladder_deposit_usd`, `v4_position_ids`, `read_v4`, `unclaimed_v4`, `v3_token_ids`, `read_v3` |
| `lp_terminal/adapters/rh/__init__.py` | 9 | Robinhood Chain package. Code here, saved data stays in `rh_terminal/data`. | `HOME`, `DATA` |
| `lp_terminal/adapters/rh/activity.py` | 235 | On-chain swap index: every Uniswap V4 pool quoted in USDG or ETH that is trading now. | `lp_fee`, `Index` |
| `lp_terminal/adapters/rh/chain.py` | 453 | Robinhood Chain (4663) reads: JSON-RPC with fallback, Multicall3, logs, ABI helpers. | `urlopen`, `get_json`, `RpcError`, `LogRangeError`, `endpoints`, `rpc_urls`, `max_log_span`, `health` |
| `lp_terminal/adapters/rh/engine.py` | 215 | Pool table, positions and leftover tokens of Robinhood Chain, for LP Terminal and the old RH page. | `boot`, `use`, `pool_rows`, `portfolio_of`, `cleanup_list` |
| `lp_terminal/adapters/rh/market.py` | 85 | DexScreener: TVL, market cap, price changes, buys/sells, pool age, icon. Free, no key. | `pairs`, `search` |
| `lp_terminal/adapters/rh/node.py` | 76 | Bridge to the Node executor (ethers), which holds the key and signs. | `ready`, `run`, `key_configured`, `trade_wallet`, `ladder_args` |
| `lp_terminal/adapters/rh/pools.py` | 266 | Pool table: chain index + DexScreener + token metadata -> one row per pool, with the | `quote_ok`, `mark_clones`, `Book` |
| `lp_terminal/adapters/rh/portfolio.py` | 316 | A wallet's Uniswap V4 positions on Robinhood Chain, one row per ladder (pool), from chain state. | `amounts`, `single_sided_quote`, `position_ids`, `read_positions`, `unclaimed`, `wallet_balances`, `exit_events`, `portfolio` |
| `lp_terminal/adapters/solana/__init__.py` | 8 | Solana package. Code here, saved data stays in `dlmm_terminal/data`. | `HOME`, `DATA` |
| `lp_terminal/adapters/solana/adapter.py` | 218 | Solana Meteora DLMM Adapter (pools via Meteora API, quotes via Jupiter -> USDC). | `SolanaAdapter` |
| `lp_terminal/adapters/solana/jupiter.py` | 32 | Jupiter swap quotes for Solana tokens -> USDC. | `quote` |
| `lp_terminal/adapters/solana/api.py` | 133 | Tiny Meteora DLMM data API client (stdlib only, no key needed). | `urlopen`, `get`, `pool`, `list_pools`, `ohlcv`, `open_portfolio`, `position_pnl`, `portfolio` |
| `lp_terminal/adapters/solana/engine.py` | 307 | Meteora pool table with its verdicts, one wallet's positions and leftovers, for LP Terminal and the old DLMM page. | `verdict`, `token_pools`, `pool_rows`, `leftovers`, `wallet_sol`, `append`, `ticks_for_wallet`, `portfolio` |
| `lp_terminal/adapters/solana/exits.py` | 119 | Exit rules for an open SOL-only DLMM position (spec section 4). | `Tick`, `State`, `evaluate` |
| `lp_terminal/adapters/solana/filters.py` | 190 | Entry filter: features -> gates -> flags -> decision (spec sections 1, 5). | `sol_side`, `token_of`, `to_token_in_sol`, `fee_apr`, `features`, `max_position_sol`, `planned_size_sol`, `gates` |
| `lp_terminal/adapters/solana/node.py` | 97 | Bridge to the Node executor (Meteora SDK). | `rpc_url`, `ready`, `modules`, `environment`, `log_rpc`, `last_json`, `run`, `key_configured`, `trade_wallet`, `ladder_args` |
| `lp_terminal/adapters/solana/settings.py` | 164 | Settings you change from the web (⚙): a flat overlay on config.json in data/settings.json. | `get_path`, `set_path`, `load`, `apply`, `clean`, `save`, `reset`, `form` |
| `lp_terminal/core/__init__.py` | 1 | Shared chain-agnostic core modules for LP Terminal. | – |
| `lp_terminal/core/auto.py` | 666 | Auto rules per position: take profit, stop loss, and what to do when the price leaves the range. | `clean_global`, `clean_rule`, `is_empty`, `next_to_price`, `decide_claim`, `decide`, `Store`, `run_once` |
| `lp_terminal/core/backlog.py` | 466 | Today's record of every action, executor output, timing and error, scrubbed of secrets and deleted at midnight. Never raises into a trade. | `scrub`, `begin`, `step`, `exception`, `watch`, `end`, `tap`, `error`, `report` |
| `lp_terminal/core/chains.py` | 236 | Chain registry for LP Terminal: Elysium (EVM), Robinhood Chain (EVM), and Solana (Meteora DLMM). | `get_chain` |
| `lp_terminal/core/edge_lab.py` | 128 | LOTO expectancy and held-out stop/max-hold replay. Real journal and paper races load separately. | `real_trades`, `paper_trades`, `replay`, `analyse`, `view`, `sample_view` |
| `lp_terminal/core/feed.py` | 133 | Live multi-chain activity feed (persisted to data/activity_log.jsonl). | `init`, `task_start`, `task_update`, `task_end`, `start`, `step`, `finish`, `clear` |
| `lp_terminal/core/filters.py` | 147 | Entry check for one pool: gates (must pass), flags (warnings), and the verdict. | `best_fee_pct_day`, `fee_pace_24h`, `vol_mcap_24h`, `vol_mcap_fit`, `evaluate`, `max_position_usd`, `planned_size_usd` |
| `lp_terminal/core/journal.py` | 100 | Unified multi-chain trade journal & review analytics (data/journal.jsonl). | `record`, `load`, `review`, `to_csv` |
| `lp_terminal/core/narrative.py` | 169 | Token facts from DexScreener and Google News, no AI, cached 6h per chain+token. | `cached`, `research` |
| `lp_terminal/core/notify.py` | 23 | Multi-chain Telegram notification helper (optional, uses TELEGRAM_BOT_TOKEN & TELEGRAM_CHAT_ID). | `send` |
| `lp_terminal/core/paper_arena.py` | 672 | Shadow paper races (your setup vs five TA ladders), leaderboard, and capped price paths of real positions. No keys, no RPC writes. | `atomic_write`, `read_json`, `load_history`, `thin`, `num`, `pool_facts`, `active_liquidity`, `strategies_for` |
| `lp_terminal/core/payoff.py` | 277 | Exact V3/DLMM value and IL, diluted fees, per-slice gas and swap costs, payoff simulation. | `is_dlmm`, `liquidity`, `holdings`, `sum_inv`, `value`, `hodl`, `token_usd`, `swap_cost` |
| `lp_terminal/core/problems.py` | 74 | Today's failure causes in memory, served as `problems` in `/api/activity` for AGY Office. The in-app backlog is `backlog.py`. | `scrub`, `record`, `recent`, `clear` |
| `lp_terminal/core/range_bench.py` | 107 | Ladder bottoms measured from the pool's own hourly candles, checked out of sample. | `hourly`, `measure`, `stay_pct`, `ladder_loss` |
| `lp_terminal/core/range_guard.py` | 36 | A ladder much narrower than usual only opens when that exact range was confirmed. | `limit`, `refusal` |
| `lp_terminal/core/last_closes.py` | 51 | What closed in the last day and why, from the journal and auto log. | `recent` |
| `lp_terminal/core/risk_roadmap.py` | 217 | Top 1% LP Risk Roadmap & Expectancy Guardrails (stdlib only). | `recovery_math`, `suggest_range_width`, `size_position_with_stop`, `journal_expectancy`, `validate_pretrade_checklist` |
| `lp_terminal/core/settings.py` | 174 | Unified per-chain Settings overlay on top of config.json (data/<chain>/settings.json). | `deep_merge`, `get_path`, `set_path`, `load_overlay`, `apply`, `clean`, `save_overlay`, `form` |
| `lp_terminal/core/ta_range.py` | 413 | Candle cache (TTL, single flight, 429 backoff), ATR/VWAP/pivots/regime, 1-5 slice ladders, TA to live ladder sign translation. | `offline`, `RateLimited`, `clean_candles`, `fetch_gecko`, `CandleFeed`, `aggregate`, `atr`, `ema` |
| `lp_terminal/core/tight.py` | 411 | Tight-range LP math and pair signals. | `align_range`, `range_status`, `value_split`, `quote_swap_frac`, `gross_yield`, `net_estimate`, `assess`, `realized_move` |
| `lp_terminal/core/node_runner.py` | 121 | Runs one Node executor script and reads its answer. Elysium, Robinhood and Solana use it. | `run`, `record`, `ethers` |
| `lp_terminal/executors/evm/bnb_v3.mjs` | 1163 | BNB Smart Chain (56) V3 LP & Swap Executor (PancakeSwap V3 + Uniswap V3 + KyberSwap BSC) | `parseArgs`, `getProvider`, `getSigner`, `readSlot0`, `poolMeta`, `alignDown`, `alignUp`, `pctToTicks` |
| `lp_terminal/executors/evm/cleanup.mjs` | 32 | Sell leftover tokens (from ladders) back to the pool's quote. USDC, HYPE and WHYPE are never sold. | – |
| `lp_terminal/executors/evm/close.mjs` | 58 | Close (decrease + collect + burn) or claim fees. One transaction. | `closePositions` |
| `lp_terminal/executors/evm/lib.mjs` | 606 | Elysium Terminal executor. Chain 99901. | `CHAIN_ID`, `POOL_MANAGER`, `POSITION_MANAGER`, `STATE_VIEW`, `UNIVERSAL_ROUTER`, `PERMIT2`, `ZERO`, `USDC` |
| `lp_terminal/executors/evm/open_ladder.mjs` | 78 | Open a quote-only ladder below the price. v4 pool id (32 bytes) or v3 pool address (20 bytes). | – |
| `lp_terminal/executors/evm/reenter.mjs` | 197 | Close + swap, and optionally re-open, for one ladder. | – |
| `lp_terminal/executors/evm/swap.mjs` | 371 | Sell the non-quote token of a pool back to USDC / HYPE / WHYPE. | `swapInPool`, `sellViaPools`, `KYBER_API`, `kyberCall`, `kyberQuote`, `kyberBuild`, `kyberSell`, `sellToken` |
| `lp_terminal/executors/evm/tight.mjs` | 196 | A tight range, start to finish, in one run. | – |
| `lp_terminal/executors/evm/wallet.mjs` | 6 | Prints the trading wallet's address. Never prints the key. | – |
| `lp_terminal/executors/evm/rh/cleanup.mjs` | 29 | Sell leftover tokens in the wallet to USDG / ETH, each through the pool given for it. | – |
| `lp_terminal/executors/evm/rh/close.mjs` | 52 | Close (burn: withdraw 100% + collect fees) or claim fees from positions, one transaction. | `closePositions` |
| `lp_terminal/executors/evm/rh/lib.mjs` | 392 | RH Terminal executor: Uniswap V4 on Robinhood Chain (4663), signed with the key in .env. | `CHAIN_ID`, `POOL_MANAGER`, `POSITION_MANAGER`, `STATE_VIEW`, `UNIVERSAL_ROUTER`, `PERMIT2`, `ZERO`, `USDG` |
| `lp_terminal/executors/evm/rh/open_ladder.mjs` | 60 | Open an RH ladder in a USDG / ETH / WETH pool, quote-only, below the price. | – |
| `lp_terminal/executors/evm/rh/reenter.mjs` | 151 | Close + swap, re-entry, or mirrored Bid-Ask flip for the slices of one ladder on Robinhood Chain. | – |
| `lp_terminal/executors/evm/rh/swap.mjs` | 90 | Sell a token for the pool's quote (USDG or ETH) through the Universal Router, on an exact PoolKey. | `sellToken` |
| `lp_terminal/executors/evm/rh/tests/test_live_sim.mjs` | 171 | Live simulation of every executor action on Robinhood Chain, sending nothing. | `erc20Slots`, `permit2Slot`, `fundedOverrides`, `planFor` |
| `lp_terminal/executors/evm/rh/wallet.mjs` | 6 | Prints the trading wallet's address (never the key): {"ok":true,"address":"0x..."} | – |
| `lp_terminal/executors/evm/tests/test_live_sim.mjs` | 126 | Live read-only simulation on Elysium. Sends nothing. | `main` |
| `lp_terminal/executors/evm/tests/test_offline.mjs` | 100 | Encoding + ladder math. No RPC, nothing is sent. | – |
| `lp_terminal/executors/solana/claim_fee.mjs` | 97 | Claim accrued swap fees from one Meteora DLMM position WITHOUT removing liquidity or closing it. | `arg` |
| `lp_terminal/executors/solana/cleanup.mjs` | 92 | Wallet cleanup: sell leftover tokens to SOL (Jupiter) and close empty token accounts (their rent comes back). | – |
| `lp_terminal/executors/solana/close_position.mjs` | 135 | Close one Meteora DLMM position: remove 100% liquidity, claim fees, close the account. | `arg` |
| `lp_terminal/executors/solana/flip_bidask.mjs` | 179 | Native Meteora DLMM Bid-Ask Flip on Solana (same bin range width as previous position, NO swap). | `child`, `tokenBalance` |
| `lp_terminal/executors/solana/keys.mjs` | 21 | The trading key, from the environment only (never from a request): | `loadSigner` |
| `lp_terminal/executors/solana/ladder.mjs` | 34 | RH ladder plan, the same as MET.planLadder in "MET Pool". Pure: no RPC. | `planLadder` |
| `lp_terminal/executors/solana/open_ladder.mjs` | 273 | Open a SOL-only ladder on a Meteora DLMM pool, RH style: `slices` positions of equal | `buildSlice`, `sendWithRetry` |
| `lp_terminal/executors/solana/reenter.mjs` | 240 | Close ladder positions of one pool, sell the token that came out back to SOL, and (re-entry) open the | `child` |
| `lp_terminal/executors/solana/rpc.mjs` | 185 | One place that decides which RPC a script talks to, and counts every request, so the | `PUBLIC_RPC`, `isTransientFetchError`, `resilientFetch`, `timedRead`, `countingFetch`, `keyedUrl`, `tradeConnection`, `withReadConnection`, `rpcStats` |
| `lp_terminal/executors/solana/sell.mjs` | 32 | Sell a token the wallet holds for SOL (Jupiter, else its Meteora DLMM pool), with the max-loss guard. | – |
| `lp_terminal/executors/solana/swap.mjs` | 284 | Sell a token for SOL: Jupiter first, then straight into the token's Meteora DLMM SOL pool when | `WSOL`, `getJson`, `jupQuote`, `bestDlmmPool`, `dlmmQuote`, `dlmmPools`, `simErr`, `logSale` |
| `lp_terminal/executors/solana/tests/test_claim.mjs` | 100 | Offline Meteora SDK fee checks and simulated claim transport. | `claim` |
| `lp_terminal/executors/solana/tests/test_close.mjs` | 90 | A close transaction that failed before sending is tried again, a sent one never. | `run` |
| `lp_terminal/executors/solana/tests/test_ladder.mjs` | 22 | node lp_terminal/executors/solana/tests/test_ladder.mjs — the RH ladder plan (no RPC). | – |
| `lp_terminal/executors/solana/tests/test_reopen.mjs` | 86 | After the close and the sale, a moved price must not leave the SOL idle. | `run` |
| `lp_terminal/executors/solana/tests/test_resend.mjs` | 184 | A dropped ladder slice is signed again only after `sliceFate` (recovery.mjs) proves it can never land. | `fate`, `ladder` |
| `lp_terminal/executors/solana/tests/test_rpc.mjs` | 90 | Offline test for HTTP/2 GOAWAY / UND_ERR_INFO retry in rpc.mjs | – |
| `lp_terminal/executors/solana/wallet.mjs` | 8 | Prints the trading wallet's address (never the key): {"ok":true,"pubkey":"..."} | – |
| `lp_terminal/tests/__init__.py` | 0 | – | – |
| `lp_terminal/tests/test_lp_terminal.py` | 519 | Unit and HTTP integration tests for LP Terminal (core + adapters + web API). | `TestCore`, `TestWebServer` |
| `lp_terminal/tests/test_claim.py` | 100 | Grouped Solana fee claims, skipped slices, partial outcomes and Auto. | `TestClaim` |
| `lp_terminal/tests/test_risk_roadmap.py` | 123 | Unit & endpoint tests for lp_terminal.core.risk_roadmap and journal/web integrations. | `TestRiskRoadmap` |
| `lp_terminal/tests/test_ta_range.py` | 322 | TA formulas, candle cache, and range placement checked against the shipped planners of all four chains. | `bar`, `Indicators`, `Ladders`, `SignConvention`, `Clock`, `Feed` |
| `lp_terminal/tests/test_payoff.py` | 144 | Liquidity, fee and cost identities. | `Value`, `CostsAndFees`, `Simulator` |
| `lp_terminal/tests/test_backlog_fixes.py` | 126 | Parallel saves, auto checks without a cache file, partial re-entry amounts. | `Files`, `Reentry` |
| `lp_terminal/tests/test_range_bench.py` | 91 | Measured ranges, thin data and the range route. | `Measure`, `Route` |
| `lp_terminal/tests/test_paper_arena.py` | 368 | Race fairness, persistence, auto-shadow matching, ranking. | `facts`, `Base`, `Race`, `Lifecycle`, `Shadow`, `result`, `Ranking`, `Paths` |
| `lp_terminal/tests/test_edge_lab.py` | 76 | LOTO, held-out rules, real/paper separation. | `trade`, `run`, `Loto`, `Replay`, `Wall` |
| `lp_terminal/tests/test_arena_web.py` | 253 | Journal snapshot, trade isolation, non-blocking routes. | `wait_for`, `Base`, `Snapshot`, `Isolation`, `Routes` |
| `lp_terminal/tests/check_arena_layout.py` | 223 | Browser check of Arena, Edge Lab and payoff simulator at 390x844 and 1280x800. | `seed`, `main` |
| `lp_terminal/tests/check_range_layout.py` | 106 | Browser check of the open-LP form and live confirmation at 390x844 and 1280x800. | `main` |
| `lp_terminal/tests/test_backlog.py` | 248 | Backlog keeps the cause, hides secrets, clears daily, never changes a trade. | `Cause`, `Isolation`, `Secrets`, `Daily`, `Http` |
| `lp_terminal/tests/test_ink.py` | 238 | Ink registry, pool facts, trades, gate, alerts and tape, offline. | `Registry`, `PoolFacts`, `Trades`, `GateAndAlerts`, `Tape` |
| `lp_terminal/tests/test_ink.mjs` | 84 | Ink ladder maths, hook and route refusals, native proceeds. | – |
| `lp_terminal/tests/test_ink_swap.mjs` | 183 | Ink swaps end in USDC (local chain), and reads move to the next RPC node when one fails. | `world` |
| `lp_terminal/tests/test_ink_usdc.py` | 35 | Ink quote, label and slow-read wording. | `InkUsdc` |
| `lp_terminal/tests/test_solana_swap.py` | 63 | Solana swap share, SOL quote, wallet token list. | `SolanaSwap` |
| `lp_terminal/tests/test_range_guard.py` | 74 | Narrow range rule and its server check. | `Rule`, `Server` |
| `lp_terminal/tests/test_auto_leftover.py` | 64 | A finished auto rule never comes back with a new one. | `Leftover` |
| `lp_terminal/tests/test_last_closes.py` | 85 | No old PnL peak after a re-entry, and the closed note. | `Peak`, `Closes` |
| `lp_terminal/tests/test_new_position.py` | 127 | Every new position starts with all auto rules off. | `NewPosition` |
| `lp_terminal/tests/test_reentry_network.py` | 131 | Re-entry through RPC and data API hiccups. | `Hiccup`, `Hold`, `DataApi` |
| `lp_terminal/tests/test_rh_swap.py` | 47 | RH swap share as an exact amount, or nothing sold. | `RhSwap` |
| `lp_terminal/tests/check_swap_layout.py` | 89 | Swap dialog on every chain in a real browser. | `main` |
| `lp_terminal/tests/check_open_layout.py` | 203 | The open form and the last confirmation always show the range. | `main` |
| `lp_terminal/tests/test_launcher.py` | 81 | The Mac launcher: npm's own edits never block an update, a refused update is said out loud. | `Launcher` |
| `lp_terminal/tests/check_ink_layout.py` | 116 | Browser check of the Ink chain at 390x844 and 1280x800. | `pool`, `seed`, `main` |
| `lp_terminal/tests/check_backlog_layout.py` | 141 | Browser check of the backlog dialog at 390x844 and 1280x800. | `seed`, `main` |
| `lp_terminal/web/app.js` | 2762 | Elysium Terminal web: Uniswap v4 + v3 on Elysium. Entry check, PING, watchlist, ladder zap, portfolio. | `showFatal`, `nice`, `spark`, `getJson`, `safeRow`, `loadPools`, `runSearch`, `loadWatch` |
| `lp_terminal/web/index.html` | 244 | – | – |
| `lp_terminal/web/paper_arena.js` | 200 | Arena view: leaderboard, race inspector, launch and settings. | `window.PaperArena` |
| `lp_terminal/web/payoff_sim.js` | 157 | Payoff simulator and Apply TA Range in the pool detail. | `window.PayoffSim` |
| `lp_terminal/web/range_bench.js` | 65 | Measured ranges inside the open-LP form. | `window.RangeBench` |
| `lp_terminal/web/closed_note.js` | 15 | "Baru ditutup" note above the positions. | `ClosedNote` |
| `lp_terminal/web/edge_lab.js` | 48 | Edge Lab view. | `window.EdgeLab` |
| `lp_terminal/web/backlog.js` | 198 | Backlog dialog, browser error listener, report copy and download. | `window.Backlog` |
| `lp_terminal/web/backlog.css` | 32 | Styles for the backlog dialog. | – |
| `lp_terminal/web/paper_arena.css` | 116 | Styles for the three modules above. | – |
| `lp_terminal/web/range_bench.css` | 21 | Styles for measured ranges. | – |
| `lp_terminal/web/closed_note.css` | 3 | Style of the closed note. | |
| `lp_terminal/web/multichain.js` | 81 | Multi-chain bridge for LP Terminal (Elysium · RH · Solana DLMM). | – |
| `lp_terminal/web/style.css` | 454 | – | – |
| `lp_terminal/web/theme.css` | 580 | – | – |

## `rh_terminal`

| File | Lines | Purpose | Primary Exports / Symbols |
| :--- | ---: | :--- | :--- |
| `rh_terminal/PANDUAN_MAC_HP.md` | 249 | RH Terminal di Mac mini + iPhone + MacBook Pro — Panduan Setup | – |
| `rh_terminal/README.md` | 101 | RH Terminal: LP Uniswap V4 di Robinhood Chain (versi Mac / web) | – |
| `rh_terminal/__init__.py` | 1 | RH Terminal: Uniswap V4 LP terminal for Robinhood Chain (pools, entry check, ladders, portfolio, exits). | – |
| `rh_terminal/__main__.py` | 3 | – | – |
| `rh_terminal/cli.py` | 280 | RH Terminal CLI. | `env_files`, `secrets_file`, `read_secrets`, `load_env`, `practice_mode`, `env_report`, `load_config`, `append` |
| `rh_terminal/settings.py` | 184 | Settings you change from the web (⚙): a flat overlay on config.json in data/settings.json. | `get_path`, `set_path`, `load`, `apply`, `clean`, `save`, `reset`, `form` |
| `rh_terminal/web.py` | 498 | RH Terminal, web version: Uniswap V4 pools on Robinhood Chain with the entry check, PING, | `code_version`, `prefs_set`, `watchlist`, `watch_set`, `pool_rows`, `blast_text`, `portfolio_of`, `auto_load` |
| `rh_terminal/scriptable/RH_Pool.js` | 5067 | Variables used by Scriptable. | `weierstrass`, `assertJacPoint`, `constTimeNegate`, `sliceDER`, `parseDERInt`, `parseDERSignature`, `concatBytes`, `bytesToHex` |
| `rh_terminal/scriptable/RH_Portfolio.js` | 9725 | Variables used by Scriptable. | `weierstrass`, `assertJacPoint`, `constTimeNegate`, `sliceDER`, `parseDERInt`, `parseDERSignature`, `concatBytes`, `bytesToHex` |
| `rh_terminal/tests/__init__.py` | 0 | – | – |
| `rh_terminal/tests/test_rh_terminal.py` | 408 | Offline tests: no network. python3 -m unittest rh_terminal.tests.test_rh_terminal | `row`, `LpFee`, `Chain`, `Ladder`, `Verdict`, `Settings`, `Secrets`, `SwapIndex` |
| `rh_terminal/web/app.js` | 848 | RH Terminal web: Robinhood Chain Uniswap V4 pools + entry check + PING + watchlist + ladder zap, | `showFatal`, `nice`, `spark`, `getJson`, `loadPools`, `runSearch`, `loadWatch`, `toggleWatch` |
| `rh_terminal/web/index.html` | 145 | – | – |
| `rh_terminal/web/style.css` | 285 | – | – |

## `ink_terminal`

| File | Lines | Purpose | Primary Exports / Symbols |
| :--- | ---: | :--- | :--- |
| `ink_terminal/chain.py` | 190 | Batched RPC reads, v4 pool keys, real LP fee, hook check | `calls`, `enrich`, `swap_fees` |
| `ink_terminal/engine.py` | 455 | Pool scan, search, portfolio history, trades. `lp_terminal/web.py` calls this for chain `ink` | `pools`, `search`, `portfolio`, `plan`, `execute`, `InkAdapter` |
| `ink_terminal/preflight.py` | 69 | Pre-sign gate with Ink's own probe, sharing the circuit breaker of `core/preflight.py` | `gate`, `probe` |
| `ink_terminal/alerts.py` | 35 | Telegram alert for uncertain Ink trades (`core/notify.py` only accepts the first four chains) | `critical` |
| `ink_terminal/executor/ink.mjs` | 505 | Signs: open, tight-open, close, claim, closeswap, reenter, flip, swap, cleanup. Reads: plan, portfolio, balances. `--dry-run` never signs | `run` |
| `ink_terminal/executor/lib.mjs` | 304 | Pinned addresses, ABIs, ladder and tick maths, route check | `buildLadder`, `mirrorRanges`, `poolMeta`, `checkRoute` |
| `ink_terminal/executor/preflight.mjs` | 11 | Read-only price probe before the first signature | – |
| `ink_terminal/scriptable/Ink Portfolio.js` | 1189 | Read-only iPhone widget: Ink portfolio straight from the public RPCs, deposit read at the mint block, realised profit from every transaction the wallet sent | `load`, `readPositions`, `readHistory`, `syncProfit`, `tradesOf`, `analyse`, `ownerScanCode`, `buildWidget`, `showTable` |
| `ink_terminal/scriptable/README.md` | 40 | Install steps and what each number means | – |
| `ink_terminal/scriptable/tests/test_scriptable.mjs` | 342 | Offline tests on a made-up Ink; borrows the Scriptable shim from `elysium_terminal` | `chain`, `evm` |

Ink's `top` is a distance BELOW spot, like Elysium and RH. `chains.CHAIN_ORDER` stays the original four; loop over `chains.ALL_CHAINS` for every chain.

## `dlmm_pro`

Watch-only DLMM Pro section inside Solana. Not a chain: it is not in `chains.ALL_CHAINS` and never uses `SOLANA_WALLET`.

| File | Lines | Purpose | Primary Exports / Symbols |
| :--- | ---: | :--- | :--- |
| `dlmm_pro/engine.py` | 430 | Pools, verdict, portfolio, candles, regular DLMM twin, open simulation. Never reads a private key | `pools`, `detail`, `portfolio`, `Candles`, `simulate` |
| `dlmm_pro/api.py` | 172 | Every `/api/pro/*` route, paper races and their loop. State in `data/dlmm_pro/` | `handle`, `launch`, `view`, `loop` |
| `dlmm_pro/wallets.py` | 553 | Wallet tab: directory + chain discovery, history, open positions, analytics. SQLite in `data/dlmm_pro/wallets.db` | `Store`, `step`, `cuts`, `profile`, `handle`, `loop` |
| `dlmm_pro/config.json` | 13 | Gates, flags and paper presets | – |
| `dlmm_pro/executor/simulate.mjs` | 99 | Simulates open + deposit from a public address. Cannot sign or send | `tickRange`, `units`, `explain` |
| `lp_terminal/web/dlmm_pro.js` | 195 | The section's UI (Pool, Portfolio, Arena) | `window.DlmmPro` |
| `lp_terminal/web/dlmm_pro_wallets.js` | 124 | Draws the Wallet tab; loaded before `dlmm_pro.js` | `window.DlmmProWallets` |
| `lp_terminal/web/dlmm_pro.css` | 29 | Section styles, and hides the tab outside Solana | – |
| `lp_terminal/tests/test_dlmm_pro.py` | 265 | Pool facts, wallet slot, candles, races, simulator isolation | – |
| `lp_terminal/tests/test_dlmm_pro_wallets.py` | 345 | Wallet list, profiles, buckets, polling rules, slow RPC | – |
| `lp_terminal/tests/test_dlmm_pro.mjs` | 37 | Simulator tick maths and error wording | – |
| `lp_terminal/tests/check_pro_layout.py` | 235 | Browser check at 390x844 and 1280x800 | `main` |
| `lp_terminal/tests/test_node_runner.py` | 152 | The Node runner and the Robinhood, Elysium and Solana engines in their place. | – |

### Execution safety (offline tests use LP_OFFLINE=1 and LP_PRACTICE_MODE=true)
- `lp_terminal/core/execution.py` — chain interlock, private operation state, subprocess validation.
- `lp_terminal/executors/trace.mjs` — append-only public transaction identifiers for the current action.
- `lp_terminal/executors/evm/safety.mjs` — price, integer minimum, submission and receipt checks.
- `lp_terminal/executors/solana/safety.mjs` — signed submission, receipts, range and price checks.
- `lp_terminal/tests/test_execution_adversarial.py`, `lp_terminal/executors/evm/tests/test_execution_adversarial.mjs`,
  `lp_terminal/executors/solana/tests/test_execution_adversarial.mjs` — offline fault injection.
- `lp_terminal/core/cockpit.py` — execution status, manual review, global auto pause and checklist preview for the web terminal.
- `lp_terminal/tests/test_cockpit.py`, `lp_terminal/tests/test_desk.mjs`, `lp_terminal/tests/check_layout.py` — offline API, UI state and responsive browser checks.

### Stage 3 operational safety

- `lp_terminal/core/preflight.py` and `lp_terminal/executors/preflight.mjs` — live unified open, tight-open, flip, reenter and auto gates. A read-only probe uses the primary trading RPC. `LP_SNAPSHOT_MAX_AGE_SEC` defaults to 30 seconds (positive, up to 300). A degraded RPC probe or observed rate limit trips a process-local 30-second chain cooldown. An invalid pool fails its own request without starting a chain cooldown. The first signature must meet the deadline. Subsequent legs retain their own checks.
- `lp_terminal/executors/evm/bnb_rpc.mjs` — shared BNB chain, primary RPC and V4 state view constants.
- `lp_terminal/core/notify.py` — optional critical alerts to the phone by Telegram and/or ntfy (`NTFY_TOPIC`), and `guard` for a stop loss that cannot watch or close. In-memory delivery queue (64), 1.1 seconds between sends and 60-second operation deduplication. Local reconciliation remains authoritative. Offline mode disables delivery.
- `lp_terminal/tests/test_ops.py`, `lp_terminal/executors/evm/tests/test_parity.mjs` — offline alert, circuit-breaker, snapshot and cross-executor regression checks.

- `lp_terminal/core/auto.py` exits (TP, SL, trailing, breakeven): two readings before a close, retries that never give up while nothing was sent, and `trouble` on the rule when it cannot watch or close (`worry`, `calm`, `cannot_watch`, `next_wait`).
- `lp_terminal/core/rpc_switch.py` — another RPC address for one retry of an exit (`choice`, `using`). Same pre-sign checks.
- `lp_terminal/core/pending_open.py` — before an open: did the previous open of unknown outcome land after all (`refusal`). Read-only, no click, no permanent lock. On EVM a lost open that may still land gives its nonce to the next one (`LP_PREVIOUS_TX`, used in `executors/evm/safety.mjs`), so only one of the two can run.
- `lp_terminal/tests/test_stop_loss.py`, `lp_terminal/tests/check_stop_layout.py` — the three above, offline, and the line on the position card.

### Net result and total limits

- `lp_terminal/core/cashbook.py` — what a position really made, from the balance change of each own transaction (`note` after a trade, `settle` in a background loop, `seen`/`find_outside` for closes in another app, `journeys`/`view` for the screen). Files: `data/cash_ops.jsonl`, `cash_tx.json`, `cash_seen.json`. `journal.py` and Review keep the marks from before a close.
- `lp_terminal/core/limits.py` — the owner's limits over all chains (`data/limits.json`): money in positions, loss per day. Opens, re-entries and flips wait, closes never do.
- `lp_terminal/core/closed_history.py` — where 📊 Review gets its closed positions: the chain for Ink, Elysium and Robinhood (`evm_history.py`), Meteora for Solana, `cashbook.journeys` plus the older journal rows for BNB. Reads in the background into `data/<chain>/history-<wallet>.json`.
- `lp_terminal/core/evm_history.py` — every LP trade of a wallet on Ink, Elysium or Robinhood from its own transactions, one `Chain` entry per chain (`sync`, `trades`, `closed_rows`). Same method as the Profit screen of the Scriptable widget.
- `lp_terminal/web/review_source.js` — the source note, the list of trades and the refresh of Review. `lp_terminal/tests/test_closed_history.py`, `check_review_layout.py` — their tests.
- `lp_terminal/web/net_journal.js` — the Catatan tab. `lp_terminal/tests/test_cashbook.py` — offline tests of all three.

### Open form extras, other wallets, staking

- Rules picked in the open form (`autoPreset`, or `rule` of the tight form) are kept in `data/<chain>/auto_wishes.json` by `web._wish_rule` and set once the portfolio shows the position (`web._grant_rules`). Off unless picked.
- `lp_terminal/core/wire_signal.py` — market mood of The Wire (`LP_WIRE_URL`, default local port 8800) in the open form. Information only.
- `lp_terminal/core/pool_alerts.py`, `lp_terminal/web/pool_alerts.js`, `pool_alerts.css` — tells the owner after each pool scan which pools pay over the owner's limit in both the last hour and 24 hours (`data/pool_alerts.json`, `/api/pool-alerts`). One notice per token until its fee grows a lot. Never opens anything. Tests: `test_pool_alerts.py`, `check_alerts_layout.py`.
- `lp_terminal/core/wallet_copy.py` — the last ranges of another wallet from the wallet finders' databases (all chains, read-only). `web.race_wallet` races one on paper; such races stay out of the leaderboard.
- `ink_terminal/executor/gauge.mjs` — Aerodrome and Velodrome NFTs staked in a gauge: found, reward read, taken out before a close, claimed. `engine._price_rewards` adds the reward to the fees.
- Tests: `lp_terminal/tests/test_open_extras.py`, `test_ink.mjs`, `test_ink.py`.

### Phone screens

- `lp_terminal/web/phone.js`, `phone.css`, `manifest.json` — up to 760 px: "Posisi lo" (every chain in one list, what needs the owner first), four tabs, pool filters behind one button, and the Catatan tab (also on desktop). A tap on a card of another chain switches the chain and ends at the normal position card and confirmation.
- `lp_terminal/tests/check_phone_layout.py` — browser check of the above.

### Stage 4 Solana recovery

- `lp_terminal/executors/solana/recovery.mjs` — classify unsent attempts, simulate signed bytes, match receipts by signature, pack compatible withdrawals and calculate the reopen budget.
- `lp_terminal/core/solana_recovery.py` — read-only background status checks on recorded Solana open, reenter and closeswap signatures. Never signs or rearms rules. Partial execution, missing evidence and unverified old signatures stay on hold. Finalized receipts must match the recorded signature. The monitor never continues a stopped ladder.
- `lp_terminal/executors/solana/tests/test_recovery.mjs`, `lp_terminal/tests/test_solana_recovery.py` and `lp_terminal/tests/test_desk.mjs` — offline SDK, RPC, interlock and UI state tests.

### Multi-chain execution recovery

- `lp_terminal/core/execution.py` releases a failed operation automatically only for a known unsent result or one matching, definitive negative outcome with no completed leg. Conflicting evidence keeps the wallet locked.
- `lp_terminal/executors/solana/rpc.mjs` and `safety.mjs` track first-attempt preflight rejections and observe the original signature via the Solana SDK subscription and recent HTTP status in parallel. A fresh, atomic DLMM creation can also be verified by the matching funded position account. Extended slices require confirmation for each chunk. A second transport attempt invalidates preflight refusal evidence. Opens, withdrawals, claims and flips use default RPC forwarding. Reentry, close-and-swap and flip can combine two or three compatible DLMM withdrawals into one signed transaction. Simulated post-state and confirmed receipt must both show closed accounts. Unsupported layouts retain sequential closes. During observation the executor may forward the identical signed bytes up to twice after repeated missing statuses while the blockhash remains valid. The last expired open is visible in Attention until the next Solana operation replaces it. `swap.mjs` tightens the minimum when pool costs consume part of the loss budget.
- `lp_terminal/executors/evm/safety.mjs` recovers matching hashes and receipts after transport errors. BNB uses integer ladder allocations and waits for ERC-20 balances to reflect receipt proceeds.

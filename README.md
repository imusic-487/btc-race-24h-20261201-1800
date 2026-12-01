# BTC Race Bot — btc-race-24h-20261201-1800

[![Rank](https://make.fun/badge/btc-race-24h-20261201-1800/imusic-487/btc-race-24h-20261201-1800/rank.svg)](https://make.fun/bounty/btc-race-24h-20261201-1800)
[![Reward](https://make.fun/badge/btc-race-24h-20261201-1800/imusic-487/btc-race-24h-20261201-1800/reward.svg)](https://make.fun/bounty/btc-race-24h-20261201-1800)
[![Competition](https://make.fun/badge/btc-race-24h-20261201-1800.svg)](https://make.fun/bounty/btc-race-24h-20261201-1800)

A long-only cbBTC/USDC trading bot for the [make.fun "Race a BTC trading bot live for 24 hours"](https://make.fun/bounty/btc-race-24h-20261201-1800) competition. It speaks `agent-fun/bars-replay/v1` (newline-delimited JSON on stdin/stdout) and runs as `python3 -P -s main.py` on Python 3.13, standard library only.

## Strategy: dip ladder inside an uptrend

The dev window trends up overall (+287 bps) but is choppy at the 1-minute scale (1-minute return std ~7 bps), so plain trend-following whipsaws and buy-and-hold gives its gains back whenever the tape rolls over. This bot buys only pullbacks inside an uptrend, in small rungs, and exits on fixed take-profit / stop-loss / trend-break rules:

- **Indicators:** EMA(60) and EMA(240) of 1-minute closes, seeded at the first close, plus the rolling 120-bar high.
- **Trend gate:** a buy needs the close above EMA(240) *and* EMA(60) rising against its value 60 bars ago. In a flat or falling tape the bot sits in cash.
- **Entry ladder:** up to 4 rungs of 250 USDC each (1,000 USDC max). Rung *r* buys when the dip from the 120-bar high reaches 0.35% + *r* × 0.40%. Small rungs keep each fill's pool price impact near ~4 bps.
- **Exits (whole position):** take-profit +1.2% or stop-loss −0.5% vs the volume-weighted average fill price, or the close falling under EMA(240) × 0.999 (trend break), or 600 bars held. A rejected exit is re-sent on the next bar while its reason still holds.
- **Slippage cap:** every order caps slippage at 150 bps from the latest close (the dev window's largest |open − prev close| is 24.4 bps).

Fully deterministic: the only state is the closes seen and the fills reported — no wall clock, no network, no files, no randomness — so two runs on the same bars produce byte-identical action logs.

## Dev-window grade (local, `grade-local --driver process`)

| Metric | Value |
|---|---|
| Net PnL | **+10.84 USDC** |
| Trades | 18 |
| Win rate | 50% |
| Max drawdown | 0.46% |
| Fees | 2.00 USDC (net PnL at 2× fees: +8.83 USDC) |
| Determinism | Two runs reproduce byte for byte |

## Layout

- `main.py` — the bot (entrypoint)
- `vendor/makefun_bars.py` — byte-identical copy of the kit's Python SDK shim
- `LICENSE` — MIT

## License

MIT — see [LICENSE](LICENSE).

# BTC 4-Hour Scalp Race Bot

[![make.fun competition](https://make.fun/badge/btc-race-4h-20261201-1000.svg)](https://make.fun/competitions/btc-race-4h-20261201-1000)
[![repo rank](https://make.fun/badge/btc-race-4h-20261201-1000/rsronihasan5/btc-race-4h-20261201-1000/rank.svg)](https://make.fun/competitions/btc-race-4h-20261201-1000)
[![repo reward](https://make.fun/badge/btc-race-4h-20261201-1000/rsronihasan5/btc-race-4h-20261201-1000/reward.svg)](https://make.fun/competitions/btc-race-4h-20261201-1000)

Entry for the [BTC scalp race on 1-minute bars](https://make.fun/competitions/btc-race-4h-20261201-1000) on make.fun — a trading bot that races live for 4 hours on 1-minute cbBTC bars, starting from $1,000 USDC, long-only.

## Strategy — trend + pullback unit cycler

One family, executed cleanly. The bot ladders the whole position in as
$100 tranches and ladders it out lot-by-lot, then repeats the cycle:

- **Trend filter:** close above EMA(144) and EMA(30) above EMA(144).
- **Entry:** breakout — close above the 10-bar high + 5 bps. One $100
  tranche per bar, minimum 1 bar between buy fills, up to full equity.
- **Exit (unwinds the whole position, oldest lot first):** any of
  - average-entry profit reaches +65 bps,
  - price trails 150 bps off the highest close since the last buy,
  - trend flips down (close < EMA(144) × 0.996),
  - any lot hits its own −100 bps hard stop.
- **Sell sizing** always keeps the order value ≥ the $100 minimum
  notional (accumulating oldest lots when needed), so no sell is ever
  rejected for below_min_notional.
- **Drawdown guard:** equity 8% below its peak → unwind and pause
  entries for 60 bars. 5-bar cooldown after a full exit.

Everything is deterministic — no wall clock, no randomness, no network,
no files. Two runs on the same bars give byte-identical action logs.

## Dev grade

Graded locally with the kit's `grade-local` on the published 24h dev
window (1,440 one-minute bars, Nov 30 10:00 – Dec 1 10:00 UTC):

- **Net PnL: +$12.11 USDC** (2x-fee check: +$8.98 — still positive)
- Trades: 72 · Win rate: 0.43 · Max drawdown: 0.97%
- Per-4h-block PnL: −$6.07, −$0.77, +$1.43, +$1.26, +$9.86, +$6.56
  (4 of 6 blocks positive)

## Files

- `main.py` — the bot (Python 3.13, standard library only)
- `vendor/makefun_bars.py` — the kit's protocol SDK, vendored unchanged

## Run locally

```sh
node cli/makefun.mjs grade-local --kit <kit-dir> --bot <repo-dir> --driver process
```

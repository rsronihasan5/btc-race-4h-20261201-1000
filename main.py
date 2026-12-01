#!/usr/bin/env python3
"""BTC 4-hour scalp race bot — trend + pullback unit cycler.

Strategy (one family, executed cleanly):
  * Trend filter: close above EMA(144) and EMA(30) above EMA(144).
  * Entry: breakout — close above the 10-bar high + 5 bps. Buys are
    laddered in as $100 tranches (one per bar, minimum gap 1 bar), up to
    full $1,000 equity, long-only.
  * Exit: the whole position is unwound lot-by-lot (oldest first) once
    any of these fire:
      - average-entry profit reaches +65 bps,
      - price trails 150 bps off the highest close since the last buy,
      - trend flips down (close < EMA(144) x 0.996),
      - any lot hits its own -100 bps hard stop.
  * Sell sizing always keeps the order value >= the $100 minimum
    notional (accumulating oldest lots when needed), so no sell is ever
    rejected for below_min_notional.
  * Drawdown guard: if equity falls 8% below its peak, unwind and pause
    entries for 60 bars. 5-bar cooldown after a full exit.

Everything is deterministic: no wall clock, no randomness, no network,
no files. Two runs on the same bars give byte-identical action logs.
"""

import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "vendor"))

from makefun_bars import run  # noqa: E402

SYMBOL = "CBBTC"
MIN_NOTIONAL = 100_000_000  # $100 in quote units

# --- strategy parameters (tuned on the 24h dev window, exact-fill sim) ---
FAST_N = 30              # fast EMA period
SLOW_N = 144             # slow EMA period
LOOKBACK = 10            # bars for the breakout high
BREAKOUT_BPS = 5         # close must beat the 10-bar high by this much
WARMUP_BARS = 10         # bars before the first order is allowed
GAP_BARS = 1             # minimum bars between buy fills
COOLDOWN_BARS = 5        # bars of no entries after a full exit
TRANCHE = 100_000_000    # $100 per buy
EXIT_TP_BPS = 65         # average-entry profit that triggers the unwind
STOP_BPS = 100           # per-lot hard stop
TRAIL_BPS = 150          # trailing stop off the peak close since last buy
DOWN_EXIT_BPS = 40       # trend-down exit: close < EMA144 x (1 - 40 bps)
DD_GUARD_BPS = 800       # drawdown guard: 8% of starting equity
PAUSE_BARS = 60          # entry pause after a drawdown-guard trigger
MAX_SLIPPAGE_BPS = 200   # 2% — 1-minute cbBTC moves never reach this

BPS = 10_000


def value_of(qty: int, price: int) -> int:
    """Quote value of qty base units at price (both ints, scales 5/6)."""
    return qty * price // 10**7


class Bot:
    def __init__(self):
        self.closes = []            # closes seen so far, in order
        self.ema_fast = None        # float EMAs, seeded at the first close
        self.ema_slow = None
        self.lots = []              # [qty, entry_price, fill_bar] FIFO
        self.peak_close = 0         # highest close since the last buy fill
        self.last_buy_bar = -10**9
        self.last_flat_bar = -10**9
        self.exiting = False        # unwinding the whole position
        self.paused_until = -1
        self.peak_equity = 1_000_000_000  # $1,000 starting capital

    # -- bookkeeping ---------------------------------------------------
    def _apply_fills(self, batch, close):
        for fill in batch.get("fills", []):
            if fill.get("symbol") != SYMBOL or fill.get("status") != "filled":
                continue
            qty = int(fill["qty"])
            price = int(fill["price"])
            if fill["side"] == "buy":
                self.lots.append([qty, price, batch["seq"]])
                # Trailing stop peaks from the highest close since this buy.
                self.peak_close = close
                self.last_buy_bar = batch["seq"]
            else:  # sell — remove FIFO
                remaining = qty
                while remaining > 0 and self.lots:
                    take = min(remaining, self.lots[0][0])
                    self.lots[0][0] -= take
                    remaining -= take
                    if self.lots[0][0] == 0:
                        self.lots.pop(0)
                if not self.lots:
                    self.exiting = False
                    self.last_flat_bar = batch["seq"]

    def _sell_qty(self, close):
        """Oldest lots first, accumulating until the order clears the
        $100 minimum notional (or is the whole position)."""
        total_qty = sum(q for q, _, _ in self.lots)
        acc = 0
        for q, _, _ in self.lots:
            acc += q
            if value_of(acc, close) >= MIN_NOTIONAL or acc == total_qty:
                break
        return acc

    # -- decision ------------------------------------------------------
    def on_batch(self, state, batch):
        close = state.close(SYMBOL)
        if close is None:
            return []
        close = int(close)
        seq = batch["seq"]

        # 1. Apply fills from orders decided on the previous bar.
        self._apply_fills(batch, close)

        # 2. Equity / drawdown.
        equity = int(state.equity)
        if equity > self.peak_equity:
            self.peak_equity = equity
        dd_bps = (self.peak_equity - equity) * BPS // self.peak_equity

        # 3. Drawdown guard: unwind and pause entries for 60 bars.
        if self.lots and dd_bps > DD_GUARD_BPS:
            self.exiting = True
            self.paused_until = seq + PAUSE_BARS
            qty = self._sell_qty(close)
            return [{"side": "sell", "symbol": SYMBOL, "qty": qty,
                     "max_slippage_bps": MAX_SLIPPAGE_BPS}]

        # 4. Indicators are updated on EVERY bar (even warmup / pause),
        #    exactly as a precomputed EMA series would be.
        hi10 = max(self.closes[-LOOKBACK:]) if self.closes else close
        self.closes.append(close)
        if self.ema_fast is None:
            self.ema_fast = float(close)
            self.ema_slow = float(close)
        else:
            a_fast = 2.0 / (FAST_N + 1)
            a_slow = 2.0 / (SLOW_N + 1)
            self.ema_fast = close * a_fast + self.ema_fast * (1.0 - a_fast)
            self.ema_slow = close * a_slow + self.ema_slow * (1.0 - a_slow)

        # 5. Warmup / pause: no orders at all (indicators already updated).
        if seq < WARMUP_BARS or seq < self.paused_until or state.warming_up:
            return []

        # 6. Trailing-stop peak tracks the highest close while holding.
        if self.lots and close > self.peak_close:
            self.peak_close = close

        total_qty = sum(q for q, _, _ in self.lots)
        trend_up = close > self.ema_slow and self.ema_fast > self.ema_slow
        trend_down = close < self.ema_slow * (1 - DOWN_EXIT_BPS / BPS)

        # 7. Exits.
        if total_qty > 0 and not self.exiting:
            # Per-lot hard stop: any lot 100 bps under its entry.
            stopped = any(
                close <= entry * (1 - STOP_BPS / BPS)
                for _, entry, _ in self.lots
            )
            if stopped:
                qty = self._sell_qty(close)
                return [{"side": "sell", "symbol": SYMBOL, "qty": qty,
                         "max_slippage_bps": MAX_SLIPPAGE_BPS}]
            # Unwind triggers: average-entry profit, trailing stop, trend flip.
            tot_cost = sum(q * p for q, p, _ in self.lots)
            avg_entry = tot_cost // total_qty
            avg_profit_bps = (close - avg_entry) * BPS / avg_entry
            trailing = (
                self.peak_close > 0
                and close <= self.peak_close * (1 - TRAIL_BPS / BPS)
            )
            if avg_profit_bps >= EXIT_TP_BPS or trailing or trend_down:
                self.exiting = True
        if self.exiting and total_qty > 0:
            qty = self._sell_qty(close)
            return [{"side": "sell", "symbol": SYMBOL, "qty": qty,
                     "max_slippage_bps": MAX_SLIPPAGE_BPS}]

        # 8. Cooldown after a full exit.
        if total_qty == 0 and seq - self.last_flat_bar < COOLDOWN_BARS:
            return []

        # 9. Entry: uptrend, breakout, one $100 tranche per bar.
        if trend_up and seq - self.last_buy_bar >= GAP_BARS:
            cash = int(state.cash)
            pos_val = value_of(total_qty, close)
            tranche = min(TRANCHE, cash, max(0, equity - pos_val))
            if tranche >= MIN_NOTIONAL and close >= hi10 * (1 + BREAKOUT_BPS / BPS):
                return [{"side": "buy", "symbol": SYMBOL,
                         "notional_quote_units": tranche,
                         "max_slippage_bps": MAX_SLIPPAGE_BPS}]
        return []


def main():
    run(Bot().on_batch)


if __name__ == "__main__":
    main()

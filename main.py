"""Dip-ladder BTC bot for make.fun btc-race-24h-20261201-1800.

Strategy (designed from the dev window in this session):
  The dev window trends up overall (+287 bps, max drawdown 1.94%) but is
  choppy at the 1-minute scale (1-minute return std ~7 bps), so a plain
  trend-following cross whipsaws and a plain buy-and-hold gives back its
  gains whenever the tape rolls over. This bot therefore buys only
  pullbacks inside an uptrend, in small rungs, and exits on a fixed
  take-profit / stop-loss / trend-break, so it banks the dips and never
  rides a trend break to the bottom.

  Per 1-minute bar (the "hello" message opens the session, then one
  "batch" per bar, then "done"; every reply carries its "orders"):
  - Indicators: EMA(60) and EMA(240) of closes, seeded at the first
    close, plus the rolling 120-bar high of closes.
  - Trend gate: a buy needs close > EMA(240) and EMA(60) rising
    against its value 60 bars ago. In a flat or falling tape the bot
    sits in cash instead of catching falling knives.
  - Entry ladder: up to 4 rungs of 250 USDC each (1000 USDC max, the
    whole starting capital). Rung r buys when the dip from the 120-bar
    high reaches 0.30% + r * 0.40%. Small rungs keep each fill's pool
    price impact near ~4 bps at the dev window's depth.
  - Exit, whole position at once: take-profit +1.2% or stop-loss -0.5%
    against the volume-weighted average fill price of the rungs, or the
    close falling under EMA(240) * 0.999 (trend break), or 600 bars held
    (timeout). A rejected exit is simply re-sent on the next bar while
    its reason still holds.
  - Every order caps slippage at 150 bps from the latest close (the
    dev window's largest |open - prev close| is 24.4 bps, so this binds
    only on a genuine gap).

  Determinism: the only state is the closes seen and the fills
  reported; no wall clock, no network, no files, no randomness, so two
  runs on the same bars produce byte-identical action logs.
"""

import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "vendor"))
import makefun_bars

SYMBOL = "CBBTC"
RUNG_QUOTE_UNITS = 250_000_000  # 250 USDC per ladder rung
MAX_RUNGS = 4
DIP_FIRST_BPS = 35              # rung 0 buys at a 0.35% dip
DIP_STEP_BPS = 40               # each deeper rung needs 0.40% more dip
HI_WINDOW = 120                # bars for the rolling high
TAKE_PROFIT_BPS = 120          # +1.2% vs average fill price
STOP_LOSS_BPS = 50             # -0.5% vs average fill price
TREND_BREAK_BPS = 10           # exit when close < EMA240 * (1 - 0.10%)
MAX_HOLD_BARS = 600
MAX_SLIPPAGE_BPS = 150


class DipLadder:
    """The strategy state: EMAs, rolling high, and the fills held."""

    def __init__(self):
        self.closes = []          # every close seen, as ints (raw price units)
        self.ema60 = None         # float EMA(60) of closes
        self.ema240 = None        # float EMA(240) of closes
        self.ema60_hist = []      # EMA(60) after every bar, for the rising check
        self.entries = []         # [(fill price int, qty int)] of open rungs
        self.first_fill_bar = None

    def _step_ema(self, value, close, span):
        if value is None:
            return float(close)
        return value + (2.0 / (span + 1)) * (close - value)

    def on_bar(self, close):
        """Fold one bar's close into the indicators."""
        self.closes.append(close)
        self.ema60 = self._step_ema(self.ema60, close, 60)
        self.ema240 = self._step_ema(self.ema240, close, 240)
        self.ema60_hist.append(self.ema60)

    def on_fills(self, fills, seq):
        """Fold the batch's fills into the rung list."""
        for fill in fills:
            if fill.get("symbol") != SYMBOL or fill.get("status") != "filled":
                continue
            if fill.get("side") == "buy":
                self.entries.append((int(fill["price"]), int(fill["qty"])))
                if self.first_fill_bar is None:
                    self.first_fill_bar = int(fill["fill_bar"])
            elif fill.get("side") == "sell":
                self.entries = []
                self.first_fill_bar = None

    def rolling_high(self):
        window = self.closes[-HI_WINDOW:]
        return max(window)

    def avg_fill_price(self):
        total_qty = sum(qty for _, qty in self.entries)
        total_cost = sum(price * qty for price, qty in self.entries)
        return total_cost / total_qty

    def trend_ok(self, close):
        """Uptrend gate: above the slow EMA and the fast EMA rising."""
        if self.ema60 is None or self.ema240 is None:
            return False
        back = self.ema60_hist[max(0, len(self.ema60_hist) - 1 - 60)]
        return close > self.ema240 and self.ema60 > back


def on_batch(state, batch):
    bot = state.bot
    for bar in batch["bars"]:
        if bar["symbol"] == SYMBOL:
            bot.on_bar(int(bar["c"]))
    bot.on_fills(batch.get("fills", []), batch["seq"])

    if state.warming_up:
        return []
    close = state.close(SYMBOL)
    if close is None or bot.ema60 is None or bot.ema240 is None:
        return []

    held = state.positions.get(SYMBOL)
    orders = []

    # --- exits first: the whole position, one sell order ---
    if held is not None and held.qty > 0 and bot.entries:
        avg = bot.avg_fill_price()
        pnl_bps = (close - avg) * 10000.0 / avg
        trend_broken = close < bot.ema240 * (1 - TREND_BREAK_BPS / 10000.0)
        timed_out = (
            bot.first_fill_bar is not None
            and batch["seq"] - bot.first_fill_bar >= MAX_HOLD_BARS
        )
        if pnl_bps >= TAKE_PROFIT_BPS or pnl_bps <= -STOP_LOSS_BPS or trend_broken or timed_out:
            orders.append(
                {
                    "side": "sell",
                    "symbol": SYMBOL,
                    "qty": held.qty,
                    "max_slippage_bps": MAX_SLIPPAGE_BPS,
                }
            )
            return orders

    # --- entries: the dip ladder, one rung per reply at most ---
    if len(bot.entries) < MAX_RUNGS and state.cash >= RUNG_QUOTE_UNITS:
        dip_bps = (bot.rolling_high() - close) * 10000.0 / bot.rolling_high()
        need_bps = DIP_FIRST_BPS + len(bot.entries) * DIP_STEP_BPS
        if dip_bps >= need_bps and bot.trend_ok(close):
            orders.append(
                {
                    "side": "buy",
                    "symbol": SYMBOL,
                    "notional_quote_units": min(RUNG_QUOTE_UNITS, state.cash),
                    "max_slippage_bps": MAX_SLIPPAGE_BPS,
                }
            )
    return orders


def on_hello(state):
    state.bot = DipLadder()


makefun_bars.run(on_batch, on_hello=on_hello)

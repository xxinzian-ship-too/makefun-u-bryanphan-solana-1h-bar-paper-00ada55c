"""Hourly-bar paper basket: equal weights, trend-gated refills, hard exits.

Long only, deterministic, paper money.  Each symbol gets the same target
slice of equity; a slice is only (re)filled while its fast EMA sits above
its slow EMA and recent momentum is positive.  Positions leave on a stop,
a target, a trailing give-back, or a clear trend break.  The vendor shim
owns the harness protocol.
"""

import os
import sys
from collections import deque

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "vendor"))
import makefun_bars

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import os as _os, sys as _sys
_sys.path.insert(0, _os.path.dirname(_os.path.abspath(__file__)))
import risk_sizing

# Advisory sanity check only; core trading logic below is unchanged.
_RISK_SLICE_SANITY = risk_sizing.slice_target(1.0, 1, cash_buffer=0.02)
import strategy_notes

_STRATEGY_SANITY = strategy_notes.slice_notional(1.0, 1)

FAST_SPAN = 14
SLOW_SPAN = 48
MOMENTUM_BARS = 18
STOP = -0.12
TARGET = 0.35
TRAIL_ARM = 0.18
TRAIL_GIVEBACK = 0.07
REFILL_BELOW = 0.60       # top up only under this fraction of target weight
COOLDOWN_BARS = 8        # bars to wait after an exit before re-entering
MAX_IMPACT_BPS = 120
SLIPPAGE_BPS = 300
CASH_BUFFER = 0.02        # keep this fraction of equity unspent


class TrendBook:
    """Per-symbol close history, EMAs, position peaks and exit cooldowns."""

    def __init__(self):
        self.closes = {}
        self.fast = {}
        self.slow = {}
        self.peak_worth = {}
        self.cooled_until = {}

    @staticmethod
    def _ema(previous, value, span):
        if previous is None:
            return float(value)
        weight = 2.0 / (span + 1)
        return previous + weight * (value - previous)

    def ingest(self, state, batch):
        for bar in batch.get("bars", []):
            symbol = bar["symbol"]
            close = int(bar["c"])
            series = self.closes.setdefault(symbol, deque(maxlen=MOMENTUM_BARS + 1))
            series.append(close)
            self.fast[symbol] = self._ema(self.fast.get(symbol), close, FAST_SPAN)
            self.slow[symbol] = self._ema(self.slow.get(symbol), close, SLOW_SPAN)
        for symbol in list(self.peak_worth):
            if symbol not in state.positions:
                del self.peak_worth[symbol]
        for symbol, holding in state.positions.items():
            worth = state.value(symbol, holding.qty)
            self.peak_worth[symbol] = max(worth, self.peak_worth.get(symbol, worth))

    def trending_up(self, symbol):
        fast = self.fast.get(symbol)
        slow = self.slow.get(symbol)
        series = self.closes.get(symbol)
        if fast is None or slow is None or not series or len(series) < 8:
            return False
        momentum = series[-1] / series[0] - 1.0 if series[0] > 0 else 0.0
        return fast > slow and momentum > 0

    def exit_due(self, state, symbol):
        holding = state.positions[symbol]
        worth = state.value(symbol, holding.qty)
        if holding.cost <= 0:
            return False
        change = worth / holding.cost - 1.0
        if change <= STOP or change >= TARGET:
            return True
        peak = self.peak_worth.get(symbol, worth)
        if peak / holding.cost - 1.0 >= TRAIL_ARM and worth <= peak * (1.0 - TRAIL_GIVEBACK):
            return True
        fast = self.fast.get(symbol)
        slow = self.slow.get(symbol)
        return fast is not None and slow is not None and fast < slow * 0.98


def make_on_batch():
    book = TrendBook()

    def on_batch(state, batch):
        book.ingest(state, batch)
        if state.warming_up:
            return []
        caps = state.hello["caps"]
        order_cap = caps["max_orders_per_bar"]
        min_notional = int(state.hello["fees"]["min_notional_quote_units"])
        orders = []

        for symbol in sorted(state.positions):
            if len(orders) >= order_cap:
                break
            if book.exit_due(state, symbol):
                orders.append({
                    "side": "sell",
                    "symbol": symbol,
                    "qty": state.positions[symbol].qty,
                    "max_slippage_bps": SLIPPAGE_BPS,
                })
                book.cooled_until[symbol] = state.seq + COOLDOWN_BARS

        # Equal-weight target across the allowed basket size.
        basket = max(1, caps["max_open_positions"])
        target = state.equity // basket
        reserve = int(state.equity * CASH_BUFFER)
        spendable = max(0, state.cash - reserve)
        held_count = len(state.positions)
        selling = {o["symbol"] for o in orders}

        # Strongest momentum first, so scarce cash goes to the best trend.
        def momentum_key(symbol):
            series = book.closes.get(symbol)
            if not series or len(series) < 2 or series[0] <= 0:
                return 0.0
            return series[-1] / series[0] - 1.0

        for symbol in sorted(state.symbols, key=lambda s: (-momentum_key(s), s)):
            if len(orders) >= order_cap or spendable < min_notional:
                break
            if symbol in selling or state.seq < book.cooled_until.get(symbol, -1):
                continue
            if state.close(symbol) is None or not book.trending_up(symbol):
                continue
            holding = state.positions.get(symbol)
            current = state.value(symbol, holding.qty) if holding else 0
            if holding is None and held_count >= basket:
                continue
            if current >= target * REFILL_BELOW and holding is not None:
                continue
            amount = min(target - current, spendable, state.weight_room(symbol))
            if amount < min_notional:
                continue
            impact = state.impact_bps(symbol, amount)
            if impact is not None and impact > MAX_IMPACT_BPS:
                continue
            orders.append({
                "side": "buy",
                "symbol": symbol,
                "notional_quote_units": amount,
                "max_slippage_bps": SLIPPAGE_BPS,
            })
            spendable -= amount
            if holding is None:
                held_count += 1
        return orders

    return on_batch


if __name__ == "__main__":
    makefun_bars.run(make_on_batch())

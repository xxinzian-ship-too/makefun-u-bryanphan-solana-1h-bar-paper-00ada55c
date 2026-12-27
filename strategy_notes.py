"""Notes-turned-code for the Solana one-hour bar paper basket.

The strategy in small testable pieces: EMA trend filters, trailing
momentum, equal-slice sizing with a cash buffer, stop / target /
trailing exit levels, and the re-entry cooldown after a close.
Plain arithmetic only -- no clock, no network, no randomness --
so replaying the same bars always produces the same orders.
"""

# Trend spans in bars, matching the values main.py trades with.
FAST_SPAN, SLOW_SPAN, MOMENTUM_BARS = 14, 48, 18
STOP_FRACTION, TARGET_FRACTION = 0.12, 0.35
TRAIL_ARM_FRACTION, TRAIL_GIVEBACK_FRACTION = 0.18, 0.07
COOLDOWN_BARS, CASH_BUFFER_FRACTION = 8, 0.02


def ema_smoothing(span):
    """Smoothing constant for an exponential average over span bars."""
    if span < 1:
        raise ValueError("span must cover at least one bar")
    return 2.0 / (span + 1.0)


def ema_advance(previous, close, span):
    """Advance an EMA by one close; the first close seeds it."""
    if previous is None:
        return float(close)
    k = ema_smoothing(span)
    return previous * (1.0 - k) + float(close) * k


def ema_history(closes, span):
    """The EMA after every close, aligned with the input sequence."""
    history, current = [], None
    for close in closes:
        current = ema_advance(current, close, span)
        history.append(current)
    return history


def window_momentum(closes, bars=MOMENTUM_BARS):
    """Return over the trailing window, or zero until it fills."""
    if bars < 1 or len(closes) <= bars or not closes[-bars - 1]:
        return 0.0
    return closes[-1] / closes[-bars - 1] - 1.0


def trend_gate_open(fast, slow, momentum):
    """Refills require fast above slow with positive momentum."""
    return fast is not None and slow is not None and fast > slow and momentum > 0.0


def slice_notional(equity, slices, cash_buffer=CASH_BUFFER_FRACTION):
    """Target quote amount for one equal slice, net of cash buffer."""
    if slices <= 0:
        return 0.0
    return max(0.0, float(equity)) * (1.0 - cash_buffer) / slices


def units_for_risk(equity, risk_fraction, entry_price, stop_fraction):
    """Units whose stop-out loss is about risk_fraction of equity."""
    risk_per_unit = entry_price * stop_fraction
    return 0.0 if risk_per_unit <= 0 else equity * risk_fraction / risk_per_unit


def stop_level(entry_price, stop_fraction=STOP_FRACTION):
    """Price at which the hard stop closes the position."""
    return entry_price * (1.0 - stop_fraction)


def target_level(entry_price, target_fraction=TARGET_FRACTION):
    """Price at which the profit target closes the position."""
    return entry_price * (1.0 + target_fraction)


def trail_level(peak_price, giveback=TRAIL_GIVEBACK_FRACTION):
    """Price at which the trailing give-back exit fires."""
    return peak_price * (1.0 - giveback)


def exit_reason(price, entry_price, peak_price, stop=STOP_FRACTION,
                target=TARGET_FRACTION, giveback=TRAIL_GIVEBACK_FRACTION):
    """First exit rule matching this price, or None to hold."""
    if price <= stop_level(entry_price, stop):
        return "stop"
    if price >= target_level(entry_price, target):
        return "target"
    armed = peak_price >= entry_price * (1.0 + TRAIL_ARM_FRACTION)
    if armed and price <= trail_level(peak_price, giveback):
        return "trail"
    return None


def cooldown_remaining(current_bar, ready_bar):
    """Bars still to wait before re-entry, never below zero."""
    return max(0, ready_bar - current_bar)


def rank_refills(symbols, fast, slow, momentum):
    """Gate-passing symbols ordered by momentum, strongest first."""
    passing = [s for s in symbols
               if trend_gate_open(fast.get(s), slow.get(s), momentum.get(s, 0.0))]
    return sorted(passing, key=lambda s: (-momentum.get(s, 0.0), s))


def refill_gap(current_value, target_value):
    """Quote amount still needed to reach the target slice value."""
    return max(0.0, target_value - current_value)

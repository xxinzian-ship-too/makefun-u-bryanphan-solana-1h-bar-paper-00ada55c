"""Risk-sizing utilities for the hourly-bar paper basket.

Pure standard-library functions covering slice sizing, exit levels,
re-entry cooldowns and slippage budgeting.  They advise the strategy;
they do not place orders or touch the harness protocol.
"""
import math

__all__ = ["slice_target", "risk_based_units", "exit_levels", "giveback_hit",
           "bars_until_reentry", "reentry_allowed", "slippage_budget_bps",
           "expected_fill_price", "cash_reserve", "weight_gap"]


def _positive(value):
    return isinstance(value, (int, float)) and math.isfinite(value) and value > 0


def slice_target(equity, symbol_count, cash_buffer=0.02):
    """Equal-weight target per symbol after keeping a cash buffer."""
    if not _positive(equity) or symbol_count <= 0:
        return 0.0
    return equity * (1.0 - min(max(cash_buffer, 0.0), 0.5)) / symbol_count


def risk_based_units(equity, price, risk_fraction=0.01, stop_fraction=0.12):
    """Units such that hitting the stop risks ``risk_fraction`` of equity."""
    if not _positive(equity) or not _positive(price) or stop_fraction <= 0:
        return 0.0
    return equity * max(risk_fraction, 0.0) / (price * stop_fraction)


def exit_levels(entry, stop=-0.12, target=0.35):
    """(stop_price, target_price) pair for a long entered at ``entry``."""
    if not _positive(entry):
        return (0.0, 0.0)
    return (entry * (1.0 + min(stop, 0.0)), entry * (1.0 + max(target, 0.0)))


def giveback_hit(peak_worth, worth, arm_fraction=0.18, giveback=0.07):
    """True when an armed trailing give-back has been surrendered."""
    if not _positive(peak_worth) or worth < 0:
        return False
    return peak_worth >= 1.0 + arm_fraction and worth <= peak_worth - giveback


def bars_until_reentry(current_bar, cooled_until):
    return max(0, int(cooled_until) - int(current_bar))


def reentry_allowed(current_bar, cooled_until, trend_ok, momentum_ok):
    """Re-entry needs cooldown served plus trend/momentum agreement."""
    return bars_until_reentry(current_bar, cooled_until) == 0 and trend_ok and momentum_ok


def slippage_budget_bps(notional, average_volume, cap_bps=300):
    """Budgeted slippage in bps, scaled by participation and capped."""
    if notional <= 0:
        return 0.0
    if not _positive(average_volume):
        return float(cap_bps)
    participation = min(notional / average_volume, 1.0)
    return min(8.0 + 180.0 * participation ** 0.5, float(cap_bps))


def expected_fill_price(reference, bps, side="buy"):
    """Reference price worsened by ``bps`` in the adverse direction."""
    if not _positive(reference):
        return 0.0
    shift = max(bps, 0.0) / 10000.0
    return reference * (1.0 + shift) if side == "buy" else reference * (1.0 - shift)


def cash_reserve(equity, cash_buffer=0.02):
    return equity * min(max(cash_buffer, 0.0), 0.5) if _positive(equity) else 0.0


def weight_gap(current_worth, target_worth):
    """Signed gap to target weight; positive means room to top up."""
    return target_worth - max(current_worth, 0.0) if target_worth > 0 else 0.0

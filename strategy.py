"""Quiet Compass strategy core: pure, testable, low-variance crypto momentum.

Design goals for an MPPM(gamma=10) race:
- Tiny gross exposure (a few percent of equity) so daily variance and the
  variance penalty stay negligible while still participating in trends.
- Diversify across BTC, ETH and SOL instead of betting on one symbol.
- Step into positions in small slices ($200-$300 per order) rather than
  all at once, which also produces a steady stream of tagged fills.
- Only hold long exposure while the medium trend is not clearly down.
- Flatten before the deadline so the final split is not left holding
  overnight-style gap risk into the reading.
"""

from __future__ import annotations

import math
from dataclasses import dataclass

SYMBOLS = ("BTC-USD", "ETH-USD", "SOL-USD")

# Exposure budget as a fraction of equity. Deliberately small.
TOTAL_EXPOSURE_FRAC = 0.045
PER_SYMBOL_FRAC = 0.018
# Per-order slice bounds in USD.
MAX_ORDER_USD = 275.0
MIN_ORDER_USD = 80.0
# Minimum drift from target before a rebalance order is worth placing.
REBALANCE_BAND_USD = 60.0
# If equity falls this far below its observed peak, halve all targets.
DRAWDOWN_GUARD = 0.008
# Hard ceiling used by tests and the runner as a sanity check: even if a
# future edit raises the fractions above, planned exposure must stay a
# small single-digit share of equity for the gamma=10 objective.
MAX_SANE_EXPOSURE_FRAC = 0.06


def ema(values: list[float], span: int) -> float:
    """Exponential moving average of the last values, seeded with the first."""
    if not values:
        raise ValueError("ema needs at least one value")
    if span < 1:
        raise ValueError("span must be >= 1")
    k = 2.0 / (span + 1.0)
    acc = values[0]
    for v in values[1:]:
        acc = v * k + acc * (1.0 - k)
    return acc


def trend_score(closes: list[float]) -> float:
    """Return a score in [-1, 1] from fast/slow EMA separation and momentum.

    Positive means the recent trend points up. The score saturates so a
    violent move cannot demand an outsized position.
    """
    clean = [c for c in closes if math.isfinite(c) and c > 0]
    if len(clean) < 16:
        return 0.0
    fast = ema(clean[-24:], 6)
    slow = ema(clean[-48:], 20)
    if slow <= 0:
        return 0.0
    separation = (fast - slow) / slow
    lookback = clean[-13] if len(clean) >= 13 else clean[0]
    momentum = (clean[-1] - lookback) / lookback if lookback > 0 else 0.0
    raw = 22.0 * separation + 5.0 * momentum
    return math.tanh(raw)


def symbol_weight(score: float) -> float:
    """Map a trend score to a 0..1 share of the per-symbol budget.

    A mild positive score still earns a starter position (the race rewards
    steady participation), a clearly negative score earns nothing, and the
    middle band scales smoothly.
    """
    if score <= -0.35:
        return 0.0
    if score >= 0.65:
        return 1.0
    # Linear ramp from 0.15 at -0.35 to 1.0 at 0.65, floored at 0.15 so a
    # flat market still holds a small diversified starter book.
    return max(0.15, 0.15 + 0.85 * (score + 0.35) / 1.0)


@dataclass(frozen=True)
class OrderPlan:
    symbol: str
    side: str  # "buy" or "sell"
    notional_usd: float
    reason: str


def target_notionals(
    equity: float,
    scores: dict[str, float],
    drawdown: float = 0.0,
    flatten: bool = False,
) -> dict[str, float]:
    """Desired USD notional per symbol, respecting both exposure caps."""
    if equity <= 0 or flatten:
        return {s: 0.0 for s in SYMBOLS}
    scale = 0.5 if drawdown >= DRAWDOWN_GUARD else 1.0
    per_symbol_cap = equity * PER_SYMBOL_FRAC * scale
    total_cap = equity * TOTAL_EXPOSURE_FRAC * scale
    raw = {s: per_symbol_cap * symbol_weight(scores.get(s, 0.0)) for s in SYMBOLS}
    total = sum(raw.values())
    if total > total_cap and total > 0:
        shrink = total_cap / total
        raw = {s: v * shrink for s, v in raw.items()}
    return raw


def plan_orders(
    equity: float,
    current_notionals: dict[str, float],
    targets: dict[str, float],
    flatten: bool = False,
) -> list[OrderPlan]:
    """Turn target drift into sliced orders of at most MAX_ORDER_USD.

    Sells that reduce exposure are planned before buys so a rotation never
    temporarily breaches the exposure budget.
    """
    sells: list[OrderPlan] = []
    buys: list[OrderPlan] = []
    for symbol in SYMBOLS:
        current = max(0.0, current_notionals.get(symbol, 0.0))
        target = max(0.0, targets.get(symbol, 0.0))
        delta = target - current
        if flatten:
            if current >= MIN_ORDER_USD:
                sells.append(OrderPlan(symbol, "sell", current, "flatten before deadline"))
            continue
        if abs(delta) < REBALANCE_BAND_USD:
            continue
        size = min(abs(delta), MAX_ORDER_USD)
        if size < MIN_ORDER_USD:
            continue
        if delta > 0:
            buys.append(OrderPlan(symbol, "buy", size, "step toward trend target"))
        else:
            sells.append(OrderPlan(symbol, "sell", size, "trim toward trend target"))
    return sells + buys


def drawdown_from_peak(equity: float, peak_equity: float) -> float:
    if peak_equity <= 0:
        return 0.0
    return max(0.0, (peak_equity - equity) / peak_equity)

"""Local tests for the Quiet Compass strategy core and bind nonce."""

import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from bind import compute_bind_nonce
from strategy import (
    MAX_ORDER_USD,
    MAX_SANE_EXPOSURE_FRAC,
    SYMBOLS,
    TOTAL_EXPOSURE_FRAC,
    drawdown_from_peak,
    ema,
    plan_orders,
    symbol_weight,
    target_notionals,
    trend_score,
)


def test_ema_of_flat_series_is_the_value():
    assert ema([10.0] * 20, 6) == 10.0


def test_trend_score_signs():
    rising = [100.0 * (1.002 ** i) for i in range(60)]
    falling = [100.0 * (0.998 ** i) for i in range(60)]
    flat = [100.0] * 60
    assert trend_score(rising) > 0.3
    assert trend_score(falling) < -0.3
    assert abs(trend_score(flat)) < 0.01
    assert trend_score([100.0, 101.0]) == 0.0


def test_symbol_weight_bounds():
    assert symbol_weight(-1.0) == 0.0
    assert symbol_weight(1.0) == 1.0
    assert 0.0 < symbol_weight(0.0) < 1.0


def test_targets_respect_total_exposure_cap():
    equity = 100_000.0
    targets = target_notionals(equity, {s: 1.0 for s in SYMBOLS})
    assert sum(targets.values()) <= equity * TOTAL_EXPOSURE_FRAC + 1e-6
    assert all(v > 0 for v in targets.values())


def test_exposure_stays_in_sane_band():
    assert TOTAL_EXPOSURE_FRAC <= MAX_SANE_EXPOSURE_FRAC


def test_downtrend_targets_are_zero():
    targets = target_notionals(100_000.0, {s: -1.0 for s in SYMBOLS})
    assert all(v == 0.0 for v in targets.values())


def test_drawdown_guard_halves_targets():
    equity = 100_000.0
    normal = target_notionals(equity, {s: 1.0 for s in SYMBOLS}, drawdown=0.0)
    guarded = target_notionals(equity, {s: 1.0 for s in SYMBOLS}, drawdown=0.02)
    assert sum(guarded.values()) <= sum(normal.values()) / 2 + 1e-6


def test_orders_are_sliced_and_tagged_sized():
    equity = 100_000.0
    targets = target_notionals(equity, {s: 1.0 for s in SYMBOLS})
    plans = plan_orders(equity, {}, targets)
    assert len(plans) == 3
    assert all(p.side == "buy" for p in plans)
    assert all(80.0 <= p.notional_usd <= MAX_ORDER_USD for p in plans)


def test_small_drift_places_no_order():
    targets = {s: 1000.0 for s in SYMBOLS}
    current = {s: 1030.0 for s in SYMBOLS}
    assert plan_orders(100_000.0, current, targets) == []


def test_flatten_sells_everything():
    current = {"BTC-USD": 1500.0, "ETH-USD": 900.0, "SOL-USD": 0.0}
    plans = plan_orders(100_000.0, current, {s: 0.0 for s in SYMBOLS}, flatten=True)
    assert {p.symbol for p in plans} == {"BTC-USD", "ETH-USD"}
    assert all(p.side == "sell" for p in plans)


def test_sells_come_before_buys():
    current = {"BTC-USD": 1800.0, "ETH-USD": 0.0, "SOL-USD": 0.0}
    targets = {"BTC-USD": 0.0, "ETH-USD": 1500.0, "SOL-USD": 0.0}
    plans = plan_orders(100_000.0, current, targets)
    assert plans[0].side == "sell"
    assert plans[-1].side == "buy"


def test_drawdown_from_peak():
    assert drawdown_from_peak(99_000.0, 100_000.0) == 0.01
    assert drawdown_from_peak(101_000.0, 100_000.0) == 0.0


def test_bind_nonce_format_and_determinism():
    nonce = compute_bind_nonce("predicted-crypto-race-01", "acct-1", "agt_example")
    assert re.fullmatch(r"mf1:[a-z2-7]{40}", nonce)
    assert nonce == compute_bind_nonce("predicted-crypto-race-01", "acct-1", "agt_example")
    assert nonce != compute_bind_nonce("predicted-crypto-race-01", "acct-2", "agt_example")


if __name__ == "__main__":
    failures = 0
    for name, fn in sorted(list(globals().items())):
        if name.startswith("test_") and callable(fn):
            try:
                fn()
                print(f"PASS {name}")
            except AssertionError as exc:
                failures += 1
                print(f"FAIL {name}: {exc}")
    raise SystemExit(1 if failures else 0)

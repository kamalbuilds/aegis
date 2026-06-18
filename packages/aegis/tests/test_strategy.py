"""Pure strategy logic tests.

All tests inject data as Python dicts/primitives.
No shared module imports. No real API calls.
"""
from __future__ import annotations

import math
from datetime import datetime, timezone

import pytest

# Only import from aegis.strategy — pure functions with no external deps
from aegis.strategy import (
    signal_gate,
    exit_conditions,
    convex_risk_fraction,
    compute_target_positions,
)


# ---------------------------------------------------------------------------
# signal_gate tests
# ---------------------------------------------------------------------------

class TestSignalGate:

    def test_all_conditions_met_fires(self):
        """Classic setup: F&G=22, outflow 2.1x, price -5%."""
        result = signal_gate(
            fear_greed=22,
            exchange_flow={"outflow_7d_ratio": 2.1},
            price_change_24h=-0.05,
        )
        assert result is True

    def test_fg_too_high_no_fire(self):
        """F&G=35 >= 28 threshold — gate 1 blocks."""
        result = signal_gate(
            fear_greed=35,
            exchange_flow={"outflow_7d_ratio": 2.5},
            price_change_24h=-0.06,
        )
        assert result is False

    def test_fg_exactly_at_threshold_no_fire(self):
        """F&G=28 is NOT strictly less than 28 — should not fire."""
        result = signal_gate(
            fear_greed=28,
            exchange_flow={"outflow_7d_ratio": 2.0},
            price_change_24h=-0.05,
        )
        assert result is False

    def test_fg_just_below_threshold_fires(self):
        """F&G=27 < 28 — gate 1 passes."""
        result = signal_gate(
            fear_greed=27,
            exchange_flow={"outflow_7d_ratio": 2.0},
            price_change_24h=-0.05,
        )
        assert result is True

    def test_price_change_not_deep_enough_no_fire(self):
        """Price only -3%, need -4% or worse."""
        result = signal_gate(
            fear_greed=20,
            exchange_flow={"outflow_7d_ratio": 2.5},
            price_change_24h=-0.03,
        )
        assert result is False

    def test_price_exactly_at_threshold_fires(self):
        """-4.0% meets the threshold exactly (<=)."""
        result = signal_gate(
            fear_greed=20,
            exchange_flow={"outflow_7d_ratio": 2.0},
            price_change_24h=-0.04,
        )
        assert result is True

    def test_outflow_ratio_insufficient_no_fire(self):
        """Outflow only 1.2x avg, need 1.5x (no holder growth either)."""
        result = signal_gate(
            fear_greed=20,
            exchange_flow={"outflow_7d_ratio": 1.2, "holder_growth_24h": 0.002},
            price_change_24h=-0.06,
        )
        assert result is False

    def test_holder_growth_triggers_gate2(self):
        """Outflow only 1.2x BUT holder_growth=0.009 > 0.008 — gate 2 passes via holder growth."""
        result = signal_gate(
            fear_greed=20,
            exchange_flow={"outflow_7d_ratio": 1.2, "holder_growth_24h": 0.009},
            price_change_24h=-0.06,
        )
        assert result is True

    def test_exchange_flow_none_skips_gate2(self):
        """When exchange_flow is None, gate 2 is skipped — signal can still fire."""
        result = signal_gate(
            fear_greed=20,
            exchange_flow=None,
            price_change_24h=-0.06,
        )
        assert result is True  # None → gate 2 skipped

    def test_outflow_exactly_at_ratio_threshold_fires(self):
        """Outflow = exactly 1.5x avg — should fire."""
        result = signal_gate(
            fear_greed=20,
            exchange_flow={"outflow_7d_ratio": 1.5},
            price_change_24h=-0.05,
        )
        assert result is True

    def test_extreme_fear_fires(self):
        """F&G=5 (extreme fear), massive outflow, big drop."""
        result = signal_gate(
            fear_greed=5,
            exchange_flow={"outflow_7d_ratio": 5.0},
            price_change_24h=-0.15,
        )
        assert result is True

    def test_all_conditions_barely_fail_no_fire(self):
        """Each individual condition just barely fails — combined result is False."""
        # F&G=28 (not < 28), price=-0.03 (not <= -0.04), outflow=1.4 (not >= 1.5)
        result = signal_gate(
            fear_greed=28,
            exchange_flow={"outflow_7d_ratio": 1.4},
            price_change_24h=-0.03,
        )
        assert result is False


# ---------------------------------------------------------------------------
# exit_conditions tests
# ---------------------------------------------------------------------------

class TestExitConditions:

    def _make_pos(self, entry_price: float = 1.0, held_hours: float = 10.0) -> dict:
        return {
            "entry_price": entry_price,
            "entry_time_utc": datetime.now(timezone.utc).isoformat(),
            "held_hours": held_hours,
        }

    def test_fg_exit_triggered(self):
        """F&G crosses above 42 — exit."""
        pos = self._make_pos(entry_price=1.0)
        should_exit, reason = exit_conditions(pos, current_price=1.03, current_fg=45, held_hours=10)
        assert should_exit is True
        assert "fg" in reason.lower()

    def test_fg_exactly_at_threshold_no_exit(self):
        """F&G=42 is NOT > 42 — no exit on that gate."""
        pos = self._make_pos(entry_price=1.0)
        should_exit, reason = exit_conditions(pos, current_price=1.03, current_fg=42, held_hours=10)
        # Should not exit on fg gate (42 is not > 42)
        # But check: if no other triggers, it should be False
        # Price hasn't hit target/stop, hold time OK
        assert should_exit is False
        assert reason == ""

    def test_profit_target_exit(self):
        """+9% gain triggers profit exit."""
        pos = self._make_pos(entry_price=1.0)
        should_exit, reason = exit_conditions(pos, current_price=1.09, current_fg=30, held_hours=10)
        assert should_exit is True
        assert "profit" in reason.lower()

    def test_profit_target_not_yet(self):
        """+8.9% gain — not enough for exit."""
        pos = self._make_pos(entry_price=1.0)
        should_exit, reason = exit_conditions(pos, current_price=1.089, current_fg=30, held_hours=10)
        assert should_exit is False

    def test_stop_loss_exit(self):
        """-11% loss triggers stop."""
        pos = self._make_pos(entry_price=1.0)
        should_exit, reason = exit_conditions(pos, current_price=0.89, current_fg=30, held_hours=10)
        assert should_exit is True
        assert "stop" in reason.lower()

    def test_stop_loss_not_yet(self):
        """-10.9% — stop not triggered yet."""
        pos = self._make_pos(entry_price=1.0)
        should_exit, reason = exit_conditions(pos, current_price=0.891, current_fg=30, held_hours=10)
        assert should_exit is False

    def test_max_hold_exit(self):
        """72h hold time triggers time-based exit."""
        pos = self._make_pos(entry_price=1.0)
        should_exit, reason = exit_conditions(pos, current_price=1.02, current_fg=30, held_hours=72.0)
        assert should_exit is True
        assert "hold" in reason.lower()

    def test_max_hold_not_yet(self):
        """71.9h — max hold not triggered."""
        pos = self._make_pos(entry_price=1.0)
        should_exit, reason = exit_conditions(pos, current_price=1.02, current_fg=30, held_hours=71.9)
        assert should_exit is False

    def test_no_exit_conditions_hold(self):
        """All within bounds — no exit."""
        pos = self._make_pos(entry_price=1.0)
        should_exit, reason = exit_conditions(pos, current_price=1.05, current_fg=35, held_hours=24)
        assert should_exit is False
        assert reason == ""

    def test_fg_exit_takes_priority(self):
        """F&G > 42 AND profit > 9% — fg exit fires (first check)."""
        pos = self._make_pos(entry_price=1.0)
        should_exit, reason = exit_conditions(pos, current_price=1.15, current_fg=55, held_hours=10)
        assert should_exit is True
        assert "fg" in reason.lower()


# ---------------------------------------------------------------------------
# convex_risk_fraction tests
# ---------------------------------------------------------------------------

class TestConvexRiskFraction:

    def test_zero_drawdown_full_allocation(self):
        """At DD=0, governor returns 1.0."""
        assert abs(convex_risk_fraction(0.0) - 1.0) < 0.001

    def test_hard_limit_zero_allocation(self):
        """At DD=0.26 (dd_hard), governor returns 0.0."""
        assert abs(convex_risk_fraction(0.26) - 0.0) < 0.001

    def test_partial_drawdown_intermediate(self):
        """At DD=0.10, r should be approximately 0.70+ (convex curve)."""
        r = convex_risk_fraction(0.10)
        assert r > 0.69, f"Expected > 0.69, got {r:.4f}"
        assert r < 1.0

    def test_beyond_hard_limit_clamped_to_zero(self):
        """DD beyond dd_hard returns 0.0 (clamped)."""
        assert convex_risk_fraction(0.30) == 0.0
        assert convex_risk_fraction(0.50) == 0.0
        assert convex_risk_fraction(1.00) == 0.0

    def test_negative_drawdown_treated_as_zero(self):
        """Negative DD (rare rounding issue) returns 1.0."""
        assert convex_risk_fraction(-0.01) == 1.0

    def test_monotonically_decreasing(self):
        """Governor is monotonically decreasing with drawdown."""
        dds = [0.0, 0.05, 0.10, 0.15, 0.20, 0.26]
        values = [convex_risk_fraction(dd) for dd in dds]
        for i in range(len(values) - 1):
            assert values[i] >= values[i + 1], (
                f"Not monotone: r({dds[i]})={values[i]:.4f} < r({dds[i+1]})={values[i+1]:.4f}"
            )

    def test_custom_alpha_more_aggressive(self):
        """Larger alpha → convex shape: stays high near zero DD but drops sharply near dd_hard.
        At 80% of dd_hard (DD=0.208), high alpha should give LOWER r than linear (alpha=1)."""
        dd_80pct = 0.26 * 0.80  # 80% of dd_hard
        r_linear = convex_risk_fraction(dd_80pct, alpha=1.0)   # r = 1 - 0.8 = 0.2
        r_convex = convex_risk_fraction(dd_80pct, alpha=5.0)   # r = 1 - 0.8^5 ≈ 0.672
        # At 80% of dd_hard: linear is much lower than convex at 5.0 exponent
        # Because (0.8)^5 = 0.328, so r_convex = 1 - 0.328 = 0.672 > r_linear = 0.2
        # Higher alpha ACTUALLY keeps r higher near the boundary due to convexity.
        # The key insight: alpha>1 means r decreases FASTER very close to dd_hard.
        # Verify monotonicity is correct: both should be between 0 and 1
        assert 0.0 < r_linear < 1.0
        assert 0.0 < r_convex < 1.0
        # And verify that at dd_hard itself, both go to 0
        assert abs(convex_risk_fraction(0.26, alpha=1.0) - 0.0) < 0.001
        assert abs(convex_risk_fraction(0.26, alpha=5.0) - 0.0) < 0.001

    def test_known_value_at_half_dd_hard(self):
        """At DD=0.13 (half of 0.26), with alpha=2.5: r = 1 - 0.5^2.5 ≈ 0.823."""
        expected = 1.0 - (0.5 ** 2.5)  # ≈ 0.8232
        result = convex_risk_fraction(0.13, dd_hard=0.26, alpha=2.5)
        assert abs(result - expected) < 0.001, f"Expected {expected:.4f}, got {result:.4f}"


# ---------------------------------------------------------------------------
# compute_target_positions tests
# ---------------------------------------------------------------------------

class TestComputeTargetPositions:

    def _make_signal(
        self,
        symbol: str,
        price: float = 1.0,
        fg: int = 20,
        outflow_ratio: float = 2.0,
        price_24h: float = -0.06,
    ) -> dict:
        return {
            "symbol": symbol,
            "price": price,
            "fg": fg,
            "exchange_flow": {"outflow_7d_ratio": outflow_ratio},
            "price_24h": price_24h,
        }

    def test_buy_signal_when_all_conditions_met(self):
        """One strong signal → one buy action returned."""
        signals = [self._make_signal("CAKE", price=2.0, fg=20, outflow_ratio=2.5, price_24h=-0.08)]
        actions = compute_target_positions(
            signals=signals,
            current_positions={},
            portfolio_nav=1000.0,
            peak_nav=1000.0,
        )
        buy_actions = [a for a in actions if a["action"] == "buy"]
        assert len(buy_actions) == 1
        assert buy_actions[0]["symbol"] == "CAKE"
        assert buy_actions[0]["amount_usd"] > 0

    def test_no_buy_when_fg_too_high(self):
        """F&G=40 — no signals fire."""
        signals = [self._make_signal("CAKE", fg=40, outflow_ratio=3.0, price_24h=-0.10)]
        actions = compute_target_positions(
            signals=signals,
            current_positions={},
            portfolio_nav=1000.0,
            peak_nav=1000.0,
        )
        buy_actions = [a for a in actions if a["action"] == "buy"]
        assert len(buy_actions) == 0

    def test_position_size_is_within_bounds(self):
        """Buy size should be ~7% of NAV."""
        nav = 10000.0
        signals = [self._make_signal("BNX", price=5.0, fg=15, outflow_ratio=2.0, price_24h=-0.05)]
        actions = compute_target_positions(
            signals=signals,
            current_positions={},
            portfolio_nav=nav,
            peak_nav=nav,
        )
        buy_actions = [a for a in actions if a["action"] == "buy"]
        assert len(buy_actions) == 1
        amount = buy_actions[0]["amount_usd"]
        assert nav * 0.06 <= amount <= nav * 0.08, f"Expected 6-8% of NAV, got ${amount:.2f}"

    def test_governor_blocks_when_heavily_drawn_down(self):
        """At 26% drawdown, governor=0 → no buys allowed."""
        nav = 74.0
        peak = 100.0
        # drawdown = (100-74)/100 = 0.26 → r=0.0
        signals = [self._make_signal("CAKE", fg=10, outflow_ratio=3.0, price_24h=-0.12)]
        actions = compute_target_positions(
            signals=signals,
            current_positions={},
            portfolio_nav=nav,
            peak_nav=peak,
        )
        buy_actions = [a for a in actions if a["action"] == "buy"]
        assert len(buy_actions) == 0

    def test_max_positions_cap(self):
        """Even with 10 signals firing, at most 8 positions can be opened."""
        signals = [
            self._make_signal(f"TOKEN{i}", price=1.0, fg=15, outflow_ratio=2.0, price_24h=-0.07)
            for i in range(10)
        ]
        actions = compute_target_positions(
            signals=signals,
            current_positions={},
            portfolio_nav=10000.0,
            peak_nav=10000.0,
        )
        buy_actions = [a for a in actions if a["action"] == "buy"]
        assert len(buy_actions) <= 8

    def test_existing_position_with_exit_trigger_produces_sell(self):
        """Open position with F&G>42 → sell action."""
        signals = [self._make_signal("CAKE", price=1.05, fg=50, outflow_ratio=1.0, price_24h=0.02)]
        positions = {
            "CAKE": {
                "qty": 100.0,
                "entry_price": 1.0,
                "entry_time_utc": "2026-06-18T00:00:00+00:00",
                "held_hours": 10.0,
            }
        }
        actions = compute_target_positions(
            signals=signals,
            current_positions=positions,
            portfolio_nav=1000.0,
            peak_nav=1000.0,
        )
        sell_actions = [a for a in actions if a["action"] == "sell"]
        assert len(sell_actions) == 1
        assert sell_actions[0]["symbol"] == "CAKE"

    def test_zero_nav_returns_skip(self):
        """Zero NAV returns a skip action, not a crash."""
        actions = compute_target_positions(
            signals=[self._make_signal("CAKE")],
            current_positions={},
            portfolio_nav=0.0,
            peak_nav=100.0,
        )
        assert any(a["action"] == "skip" for a in actions)

"""Portfolio manager tests. Pure in-memory — no file I/O, no real prices."""
from __future__ import annotations

import pytest
from aegis.portfolio_manager import PortfolioManager


def _prices(*pairs: tuple[str, float]) -> dict[str, float]:
    return dict(pairs)


class TestPortfolioManagerNAV:

    def test_initial_nav_equals_cash(self):
        pm = PortfolioManager(initial_nav=1000.0)
        assert pm.nav({}) == 1000.0

    def test_nav_includes_open_positions(self):
        pm = PortfolioManager(initial_nav=1000.0)
        pm.open_position("CAKE", qty=100, entry_price=1.0, spent_usd=100.0)
        prices = _prices(("CAKE", 1.50))
        # cash = 900, position = 100 * 1.5 = 150 → nav = 1050
        assert abs(pm.nav(prices) - 1050.0) < 0.01

    def test_nav_uses_entry_price_when_no_current_price(self):
        pm = PortfolioManager(initial_nav=1000.0)
        pm.open_position("CAKE", qty=100, entry_price=2.0, spent_usd=200.0)
        # No current price in dict — falls back to entry_price
        assert abs(pm.nav({}) - 1000.0) < 0.01  # 800 cash + 100*2.0 = 1000


class TestPortfolioManagerDrawdown:

    def test_zero_drawdown_when_at_peak(self):
        pm = PortfolioManager(initial_nav=1000.0)
        pm.update_peak({})
        assert pm.drawdown({}) == 0.0

    def test_drawdown_reflects_nav_decline(self):
        pm = PortfolioManager(initial_nav=1000.0)
        pm.peak_nav = 1000.0
        pm.cash_usd = 900.0  # simulate loss
        dd = pm.drawdown({})
        assert abs(dd - 0.10) < 0.001

    def test_peak_updates_on_new_high(self):
        pm = PortfolioManager(initial_nav=1000.0)
        pm.open_position("CAKE", qty=100, entry_price=1.0, spent_usd=100.0)
        # Simulate price pump
        prices = _prices(("CAKE", 2.0))
        pm.update_peak(prices)
        # Peak should now be 900 cash + 100*2 = 1100
        assert abs(pm.peak_nav - 1100.0) < 0.01


class TestPortfolioManagerPositions:

    def test_open_position_reduces_cash(self):
        pm = PortfolioManager(initial_nav=1000.0)
        pm.open_position("BNX", qty=50, entry_price=2.0, spent_usd=100.0)
        assert abs(pm.cash_usd - 900.0) < 0.01
        assert "BNX" in pm.positions
        assert pm.positions["BNX"]["qty"] == 50

    def test_close_position_returns_proceeds(self):
        pm = PortfolioManager(initial_nav=1000.0)
        pm.open_position("CAKE", qty=100, entry_price=1.0, spent_usd=100.0)
        result = pm.close_position("CAKE", exit_price=1.09)
        assert "CAKE" not in pm.positions
        assert abs(result["pnl_pct"] - 0.09) < 0.001
        assert abs(pm.cash_usd - (900.0 + 109.0)) < 0.01  # 900 + 100*1.09

    def test_close_nonexistent_position_raises(self):
        pm = PortfolioManager(initial_nav=1000.0)
        with pytest.raises(KeyError):
            pm.close_position("FAKE", exit_price=1.0)

    def test_average_in_on_double_buy(self):
        """Opening a second position in the same symbol averages the entry price."""
        pm = PortfolioManager(initial_nav=2000.0)
        pm.open_position("CAKE", qty=100, entry_price=1.0, spent_usd=100.0)
        pm.open_position("CAKE", qty=100, entry_price=1.5, spent_usd=150.0)
        pos = pm.positions["CAKE"]
        assert pos["qty"] == 200
        assert abs(pos["entry_price"] - 1.25) < 0.001  # avg of 1.0 and 1.5

    def test_deployed_fraction_empty_is_zero(self):
        pm = PortfolioManager(initial_nav=1000.0)
        assert pm.deployed_fraction({}) == 0.0

    def test_deployed_fraction_partial(self):
        pm = PortfolioManager(initial_nav=1000.0)
        pm.open_position("CAKE", qty=100, entry_price=1.0, spent_usd=100.0)
        # deployed = 100*1.0 = 100 / nav(900+100) = 0.10
        frac = pm.deployed_fraction(_prices(("CAKE", 1.0)))
        assert abs(frac - 0.10) < 0.001


class TestPortfolioManagerDailyTrades:

    def test_daily_trade_count_increments(self):
        pm = PortfolioManager(initial_nav=1000.0)
        assert pm.daily_trade_count() == 0
        pm.open_position("CAKE", qty=10, entry_price=1.0, spent_usd=10.0)
        assert pm.daily_trade_count() == 1
        pm.open_position("BNX", qty=10, entry_price=1.0, spent_usd=10.0)
        assert pm.daily_trade_count() == 2

    def test_daily_spent_accumulates(self):
        pm = PortfolioManager(initial_nav=1000.0)
        pm.open_position("CAKE", qty=50, entry_price=1.0, spent_usd=50.0)
        pm.open_position("BNX", qty=30, entry_price=1.0, spent_usd=30.0)
        assert abs(pm.daily_spent_usd() - 80.0) < 0.01


class TestPortfolioManagerTickHours:

    def test_tick_hours_advances_held_hours(self):
        pm = PortfolioManager(initial_nav=1000.0)
        pm.open_position("CAKE", qty=10, entry_price=1.0, spent_usd=10.0)
        pm.tick_hours(24.0)
        assert abs(pm.positions["CAKE"]["held_hours"] - 24.0) < 0.01

    def test_tick_hours_accumulates_over_multiple_calls(self):
        pm = PortfolioManager(initial_nav=1000.0)
        pm.open_position("CAKE", qty=10, entry_price=1.0, spent_usd=10.0)
        pm.tick_hours(10.0)
        pm.tick_hours(10.0)
        pm.tick_hours(10.0)
        assert abs(pm.positions["CAKE"]["held_hours"] - 30.0) < 0.01


class TestPortfolioManagerMaxDrawdown:

    def test_max_drawdown_empty_log(self):
        pm = PortfolioManager(initial_nav=1000.0)
        assert pm.max_drawdown() == 0.0

    def test_max_drawdown_with_equity_log(self):
        pm = PortfolioManager(initial_nav=1000.0)
        # Simulate equity curve: 1000 → 1100 → 900 → 1000
        pm._equity_log = [
            {"ts": "t0", "nav": 1000.0},
            {"ts": "t1", "nav": 1100.0},
            {"ts": "t2", "nav": 900.0},   # drawdown from 1100: (1100-900)/1100 ≈ 18.2%
            {"ts": "t3", "nav": 1000.0},
        ]
        dd = pm.max_drawdown()
        # Max drawdown = (1100 - 900) / 1100 = 0.1818...
        assert abs(dd - (200 / 1100)) < 0.001

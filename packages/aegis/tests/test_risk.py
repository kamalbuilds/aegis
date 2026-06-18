"""Guardrail tests with injected portfolio/order data. No shared imports, no real APIs."""
from __future__ import annotations

import pytest

from aegis.trade_decision import (
    TradeProposal,
    GuardrailDecision,
    check_guardrails,
    apply_guardrails,
    format_twak_command,
)
from aegis.config import (
    MAX_TRADE_PCT,
    MAX_DAILY_SPEND_PCT,
    MAX_SLIPPAGE_BPS,
    FLOOR_VALUE_USD,
    CHAIN_ID,
)


# Minimal eligible set for tests
ELIGIBLE = {"CAKE", "BNX", "BFIL", "ALPACA", "BURGER"}


def _buy(
    symbol: str = "CAKE",
    amount_usd: float = 50.0,
    governor_r: float = 1.0,
    slippage_bps: int = 100,
) -> TradeProposal:
    return TradeProposal(
        action="buy",
        symbol=symbol,
        amount_usd=amount_usd,
        reason="test",
        governor_r=governor_r,
        slippage_bps=slippage_bps,
    )


class TestCheckGuardrails:

    def test_valid_buy_approved(self):
        """A clean buy proposal within all limits is approved."""
        p = _buy(symbol="CAKE", amount_usd=50.0)
        d = check_guardrails(p, portfolio_nav=1000.0, daily_spent_usd=0.0, eligible_symbols=ELIGIBLE)
        assert d.approved is True
        assert d.rejection_reason == ""

    def test_wrong_chain_rejected(self):
        """Chain ID != 56 is rejected."""
        p = _buy(symbol="CAKE", amount_usd=50.0)
        d = check_guardrails(p, portfolio_nav=1000.0, daily_spent_usd=0.0, eligible_symbols=ELIGIBLE, chain_id=1)
        assert d.approved is False
        assert "wrong_chain" in d.rejection_reason

    def test_not_in_universe_rejected(self):
        """Token not in eligible universe is rejected."""
        p = _buy(symbol="SHIB", amount_usd=50.0)  # not in ELIGIBLE
        d = check_guardrails(p, portfolio_nav=1000.0, daily_spent_usd=0.0, eligible_symbols=ELIGIBLE)
        assert d.approved is False
        assert "not_eligible" in d.rejection_reason

    def test_per_trade_cap_exceeded_rejected(self):
        """Trade > 25% of NAV is rejected."""
        nav = 1000.0
        over_cap = nav * MAX_TRADE_PCT + 1.0  # just over 25%
        p = _buy(symbol="CAKE", amount_usd=over_cap)
        d = check_guardrails(p, portfolio_nav=nav, daily_spent_usd=0.0, eligible_symbols=ELIGIBLE)
        assert d.approved is False
        assert "per_trade_cap" in d.rejection_reason

    def test_per_trade_cap_exactly_approved(self):
        """Trade = exactly 25% of NAV is approved."""
        nav = 1000.0
        exactly_cap = nav * MAX_TRADE_PCT  # exactly 25%
        p = _buy(symbol="CAKE", amount_usd=exactly_cap)
        d = check_guardrails(p, portfolio_nav=nav, daily_spent_usd=0.0, eligible_symbols=ELIGIBLE)
        assert d.approved is True

    def test_daily_spend_cap_exceeded_rejected(self):
        """Already spent 59%, trade of 2% → 61% > 60% daily cap."""
        nav = 1000.0
        already_spent = nav * 0.59  # 59%
        this_trade = nav * 0.02   # 2% more → 61% total
        p = _buy(symbol="CAKE", amount_usd=this_trade)
        d = check_guardrails(p, portfolio_nav=nav, daily_spent_usd=already_spent, eligible_symbols=ELIGIBLE)
        assert d.approved is False
        assert "daily_cap" in d.rejection_reason

    def test_daily_spend_just_within_cap_approved(self):
        """Exactly at 60% total daily spend is OK (not exceeding cap)."""
        nav = 1000.0
        already_spent = nav * 0.55
        this_trade = nav * 0.05  # → 60% exactly
        p = _buy(symbol="CAKE", amount_usd=this_trade)
        d = check_guardrails(p, portfolio_nav=nav, daily_spent_usd=already_spent, eligible_symbols=ELIGIBLE)
        assert d.approved is True

    def test_slippage_too_high_rejected(self):
        """Slippage > 150bps is rejected."""
        p = _buy(symbol="CAKE", amount_usd=50.0, slippage_bps=200)
        d = check_guardrails(p, portfolio_nav=1000.0, daily_spent_usd=0.0, eligible_symbols=ELIGIBLE)
        assert d.approved is False
        assert "slippage" in d.rejection_reason

    def test_slippage_at_max_approved(self):
        """Slippage exactly at 150bps is fine."""
        p = _buy(symbol="CAKE", amount_usd=50.0, slippage_bps=150)
        d = check_guardrails(p, portfolio_nav=1000.0, daily_spent_usd=0.0, eligible_symbols=ELIGIBLE)
        assert d.approved is True

    def test_below_floor_rejected(self):
        """Portfolio below $5 floor means no trades allowed."""
        p = _buy(symbol="CAKE", amount_usd=1.0)
        d = check_guardrails(p, portfolio_nav=4.99, daily_spent_usd=0.0, eligible_symbols=ELIGIBLE)
        assert d.approved is False
        assert "floor" in d.rejection_reason

    def test_governor_zero_rejected(self):
        """Governor r=0 blocks all buys."""
        p = _buy(symbol="CAKE", amount_usd=50.0, governor_r=0.0)
        d = check_guardrails(p, portfolio_nav=1000.0, daily_spent_usd=0.0, eligible_symbols=ELIGIBLE)
        assert d.approved is False
        assert "governor" in d.rejection_reason

    def test_sell_bypasses_guardrails(self):
        """Sell actions are always approved (no guardrail checks on exits)."""
        sell = TradeProposal(
            action="sell",
            symbol="SHIB",  # not in universe — doesn't matter for sells
            amount_usd=50.0,
            reason="exit",
            governor_r=0.0,  # governor zero — doesn't matter for sells
        )
        d = check_guardrails(sell, portfolio_nav=1000.0, daily_spent_usd=999.0, eligible_symbols=ELIGIBLE)
        assert d.approved is True

    def test_hold_bypasses_guardrails(self):
        """Hold actions always pass through."""
        hold = TradeProposal(action="hold", symbol="CAKE", amount_usd=0, reason="hold")
        d = check_guardrails(hold, portfolio_nav=1000.0, daily_spent_usd=0.0, eligible_symbols=ELIGIBLE)
        assert d.approved is True


class TestApplyGuardrails:

    def test_splits_approved_and_rejected(self):
        """apply_guardrails correctly partitions proposals."""
        actions = [
            {"action": "buy", "symbol": "CAKE", "amount_usd": 50.0, "reason": "signal", "governor_r": 1.0},
            {"action": "buy", "symbol": "SHIB", "amount_usd": 50.0, "reason": "signal", "governor_r": 1.0},  # not eligible
        ]
        approved, rejected = apply_guardrails(
            proposed_actions=actions,
            portfolio_nav=1000.0,
            daily_spent_usd=0.0,
            eligible_symbols=ELIGIBLE,
        )
        assert any(d.proposal.symbol == "CAKE" for d in approved)
        assert any(d.proposal.symbol == "SHIB" for d in rejected)


class TestFormatTwakCommand:

    def test_buy_command_format(self):
        """Buy command references USDT → SYMBOL."""
        p = _buy(symbol="CAKE", amount_usd=70.0)
        d = GuardrailDecision(proposal=p, approved=True)
        cmd = format_twak_command(d)
        assert "USDT" in cmd
        assert "CAKE" in cmd
        assert "DRY RUN" in cmd
        assert "bsc" in cmd

    def test_sell_command_format(self):
        """Sell command references SYMBOL → USDT."""
        sell = TradeProposal(action="sell", symbol="BNX", amount_usd=70.0, reason="exit")
        d = GuardrailDecision(proposal=sell, approved=True)
        cmd = format_twak_command(d)
        assert "BNX" in cmd
        assert "USDT" in cmd
        assert "DRY RUN" in cmd

    def test_hold_command_no_twak(self):
        """Hold action produces no TWAK swap command."""
        hold = TradeProposal(action="hold", symbol="CAKE", amount_usd=0, reason="hold")
        d = GuardrailDecision(proposal=hold, approved=True)
        cmd = format_twak_command(d)
        assert "swap" not in cmd

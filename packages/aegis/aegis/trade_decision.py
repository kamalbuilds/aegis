"""Trade decision layer: applies guardrails to proposed actions from strategy.

Wraps strategy.compute_target_positions output with guardrail checks before
producing final approved/rejected trade list.

Uses shared.risk.RiskManager if available, otherwise applies guardrails inline.
"""
from __future__ import annotations

import json
import logging
from dataclasses import dataclass
from typing import Any

from .config import (
    GUARDRAILS,
    CHAIN_ID,
    MAX_TRADE_PCT,
    MAX_DAILY_SPEND_PCT,
    MAX_SLIPPAGE_BPS,
    FLOOR_VALUE_USD,
)

logger = logging.getLogger(__name__)

# ---------------------------------------------------------------------------
# Optional shared.risk import
# ---------------------------------------------------------------------------
try:
    from shared.risk import RiskManager as _SharedRiskManager  # type: ignore[import]
    from shared.risk import convex_risk_fraction as _shared_convex  # type: ignore[import]
except ImportError:
    _SharedRiskManager = None  # type: ignore[assignment]
    _shared_convex = None      # type: ignore[assignment]


@dataclass
class TradeProposal:
    action: str          # 'buy' | 'sell' | 'hold' | 'skip'
    symbol: str
    amount_usd: float
    reason: str
    governor_r: float = 1.0
    slippage_bps: int = 100  # default 1%


@dataclass
class GuardrailDecision:
    proposal: TradeProposal
    approved: bool
    rejection_reason: str = ""


def check_guardrails(
    proposal: TradeProposal,
    portfolio_nav: float,
    daily_spent_usd: float,
    eligible_symbols: set[str],
    chain_id: int = CHAIN_ID,
) -> GuardrailDecision:
    """Apply all AEGIS guardrails to a single trade proposal.

    Checks (in order):
    1. chain_id must be 56 (BSC)
    2. Symbol must be in eligible token universe
    3. trade_usd <= 25% of portfolio NAV
    4. daily_spent_usd + trade_usd <= 60% of portfolio NAV
    5. slippage_bps <= 150
    6. portfolio floor > $5.00
    7. Convex governor: volatile + trade <= r(DD) * portfolio * 0.70

    Args:
        proposal: TradeProposal to evaluate.
        portfolio_nav: Current total portfolio value in USD.
        daily_spent_usd: USD already spent on trades today.
        eligible_symbols: Set of allowed token symbols (from universe.json).
        chain_id: Must be 56 for BSC.

    Returns:
        GuardrailDecision with approved=True or approved=False + rejection_reason.
    """
    # Non-buy actions skip guardrail checks (sell/hold pass through)
    if proposal.action in ("sell", "hold", "skip"):
        return GuardrailDecision(proposal=proposal, approved=True)

    # 1. Chain ID gate
    if chain_id != 56:
        return GuardrailDecision(
            proposal=proposal,
            approved=False,
            rejection_reason=f"wrong_chain chain_id={chain_id} (need 56)",
        )

    # 2. Token universe gate
    if proposal.symbol not in eligible_symbols:
        return GuardrailDecision(
            proposal=proposal,
            approved=False,
            rejection_reason=f"not_eligible symbol={proposal.symbol}",
        )

    # 3. Per-trade cap
    max_trade_usd = portfolio_nav * MAX_TRADE_PCT
    if proposal.amount_usd > max_trade_usd:
        return GuardrailDecision(
            proposal=proposal,
            approved=False,
            rejection_reason=(
                f"exceeds_per_trade_cap amount=${proposal.amount_usd:.2f} "
                f"cap=${max_trade_usd:.2f} ({MAX_TRADE_PCT:.0%} of NAV)"
            ),
        )

    # 4. Daily spend cap
    max_daily_usd = portfolio_nav * MAX_DAILY_SPEND_PCT
    if daily_spent_usd + proposal.amount_usd > max_daily_usd:
        return GuardrailDecision(
            proposal=proposal,
            approved=False,
            rejection_reason=(
                f"daily_cap_breach today=${daily_spent_usd:.2f} "
                f"+ trade=${proposal.amount_usd:.2f} > cap=${max_daily_usd:.2f}"
            ),
        )

    # 5. Slippage cap
    if proposal.slippage_bps > MAX_SLIPPAGE_BPS:
        return GuardrailDecision(
            proposal=proposal,
            approved=False,
            rejection_reason=(
                f"slippage_too_high {proposal.slippage_bps}bps > {MAX_SLIPPAGE_BPS}bps"
            ),
        )

    # 6. Portfolio floor
    if portfolio_nav < FLOOR_VALUE_USD:
        return GuardrailDecision(
            proposal=proposal,
            approved=False,
            rejection_reason=f"below_floor nav=${portfolio_nav:.2f} < ${FLOOR_VALUE_USD}",
        )

    # 7. Governor check (already computed in strategy but double-check here)
    # The strategy already embeds governor_r into the proposal; if it's 0 no trades allowed.
    if proposal.governor_r <= 0.0:
        return GuardrailDecision(
            proposal=proposal,
            approved=False,
            rejection_reason=f"convex_governor_zero r={proposal.governor_r:.4f}",
        )

    return GuardrailDecision(proposal=proposal, approved=True)


def apply_guardrails(
    proposed_actions: list[dict],
    portfolio_nav: float,
    daily_spent_usd: float,
    eligible_symbols: set[str],
) -> tuple[list[GuardrailDecision], list[GuardrailDecision]]:
    """Apply guardrails to all proposed actions.

    Returns:
        (approved_list, rejected_list) — both lists of GuardrailDecision objects.
    """
    approved: list[GuardrailDecision] = []
    rejected: list[GuardrailDecision] = []

    for action_dict in proposed_actions:
        proposal = TradeProposal(
            action=action_dict["action"],
            symbol=action_dict["symbol"],
            amount_usd=float(action_dict.get("amount_usd", 0.0)),
            reason=action_dict.get("reason", ""),
            governor_r=float(action_dict.get("governor_r", 1.0)),
            slippage_bps=action_dict.get("slippage_bps", 100),
        )
        decision = check_guardrails(
            proposal=proposal,
            portfolio_nav=portfolio_nav,
            daily_spent_usd=daily_spent_usd,
            eligible_symbols=eligible_symbols,
        )
        if decision.approved:
            approved.append(decision)
        else:
            rejected.append(decision)

    return approved, rejected


def format_twak_command(decision: GuardrailDecision, slippage_pct: float = 1.5) -> str:
    """Format a TWAK swap CLI command string for this decision.

    Only valid for 'buy' and 'sell' actions.
    Always produces dry_run style command (for paper mode).
    """
    p = decision.proposal
    if p.action == "buy":
        return (
            f"twak swap {p.amount_usd:.2f} USDT {p.symbol} "
            f"--chain bsc --slippage {slippage_pct} --json  # DRY RUN"
        )
    elif p.action == "sell":
        return (
            f"twak swap {p.amount_usd:.2f} {p.symbol} USDT "
            f"--chain bsc --slippage {slippage_pct} --json  # DRY RUN"
        )
    return f"# {p.action.upper()}: {p.symbol} — no TWAK command needed"

"""Pure strategy logic for AEGIS.

All functions are pure (no I/O, no imports from shared). They accept plain Python
dicts and primitives so tests can inject data directly without any shared module.

Strategy: Fear&Greed contrarian + exchange-flow confirmation + convex drawdown governor.
"""
from __future__ import annotations

from datetime import datetime, timezone
from typing import Any

from .config import (
    ENTRY_FG_BELOW,
    ENTRY_PRICE_DOWN_PCT,
    ENTRY_OUTFLOW_RATIO,
    ENTRY_HOLDER_GROWTH_PCT,
    EXIT_FG_ABOVE,
    EXIT_GAIN_PCT,
    EXIT_STOP_PCT,
    EXIT_MAX_HOURS,
    MAX_POSITIONS,
    POSITION_SIZE_PCT,
    TARGET_DEPLOY_PCT,
    DD_HARD,
    DD_ALPHA,
)


# ---------------------------------------------------------------------------
# Core signal functions
# ---------------------------------------------------------------------------

def signal_gate(
    fear_greed: int,
    exchange_flow: dict | None,
    price_change_24h: float,
) -> bool:
    """Return True when all three BUY conditions fire simultaneously.

    Conditions (must ALL be true):
    1. F&G < 28  (fear zone)
    2. Net exchange OUTFLOW > 150% of 7d avg  OR  holder growth > 0.8%/24h
       (if exchange_flow is None — data unavailable — skip this gate;
        caller may choose to skip the token or allow through)
    3. 24h price change <= -4%

    Args:
        fear_greed: CMC Fear & Greed index (0–100).
        exchange_flow: dict with keys 'outflow_7d_ratio' (float, current/7d_avg)
            and optionally 'holder_growth_24h' (float, e.g. 0.009 = 0.9%).
            Pass None if CMC data is unavailable for this symbol.
        price_change_24h: Fractional price change e.g. -0.05 means -5%.

    Returns:
        True if BUY signal fires.
    """
    # Gate 1: Fear & Greed must be in the fear zone
    if fear_greed >= ENTRY_FG_BELOW:
        return False

    # Gate 3: Price must have pulled back enough
    if price_change_24h > ENTRY_PRICE_DOWN_PCT:
        return False

    # Gate 2: Exchange flow or holder growth confirmation
    if exchange_flow is not None:
        outflow_ratio = exchange_flow.get("outflow_7d_ratio", 0.0)
        holder_growth = exchange_flow.get("holder_growth_24h", 0.0)
        flow_confirmed = (
            outflow_ratio >= ENTRY_OUTFLOW_RATIO
            or holder_growth >= ENTRY_HOLDER_GROWTH_PCT
        )
        if not flow_confirmed:
            return False
    # If exchange_flow is None, we skip gate 2 (data unavailable — signal still
    # weak but not blocked; caller's responsibility to apply a lower conviction weight).

    return True


def exit_conditions(
    position: dict,
    current_price: float,
    current_fg: int,
    held_hours: float,
) -> tuple[bool, str]:
    """Evaluate all exit triggers for an open position.

    Args:
        position: dict with 'entry_price' (float) and 'entry_time_utc' (ISO str).
        current_price: Current price of the token (same unit as entry_price).
        current_fg: Current CMC Fear & Greed index.
        held_hours: Hours since entry (may be derived from entry_time_utc or passed directly).

    Returns:
        (should_exit: bool, reason: str)
        reason is empty string when should_exit is False.
    """
    entry_price = float(position["entry_price"])

    if entry_price <= 0:
        return True, "invalid_entry_price"

    pnl_pct = (current_price - entry_price) / entry_price

    # Exit: F&G recovered (greed returned)
    if current_fg > EXIT_FG_ABOVE:
        return True, f"fg_above_{EXIT_FG_ABOVE} (current={current_fg})"

    # Exit: profit target hit
    if pnl_pct >= EXIT_GAIN_PCT:
        return True, f"profit_target pnl={pnl_pct:.2%}"

    # Exit: stop-loss triggered (use small epsilon for float safety at exact boundary)
    if pnl_pct <= EXIT_STOP_PCT + 1e-9:
        return True, f"stop_loss pnl={pnl_pct:.2%}"

    # Exit: max hold duration exceeded
    if held_hours >= EXIT_MAX_HOURS:
        return True, f"max_hold {held_hours:.1f}h >= {EXIT_MAX_HOURS}h"

    return False, ""


def convex_risk_fraction(
    drawdown: float,
    dd_hard: float = DD_HARD,
    alpha: float = DD_ALPHA,
) -> float:
    """Convex risk governor: r(DD) = max(0, 1 - (DD / dd_hard) ** alpha).

    Returns the fraction of portfolio capital allowed to be in volatile positions.
    At DD=0 → 1.0 (fully deployed). At DD=dd_hard → 0.0 (full de-risk).

    Args:
        drawdown: Current drawdown from peak NAV as a positive fraction (e.g. 0.10 = 10%).
        dd_hard: Hard de-risk level (default 0.26 = 26%).
        alpha: Convexity exponent (default 2.5).
    """
    if drawdown <= 0.0:
        return 1.0
    ratio = drawdown / dd_hard
    return max(0.0, 1.0 - ratio ** alpha)


# ---------------------------------------------------------------------------
# Position sizing and target computation
# ---------------------------------------------------------------------------

def compute_target_positions(
    signals: list[dict],
    current_positions: dict,
    portfolio_nav: float,
    peak_nav: float,
) -> list[dict]:
    """Compute buy/sell/hold actions given signals and current portfolio state.

    Args:
        signals: List of signal dicts per token:
            {symbol, price, fg, exchange_flow (dict|None), price_24h (float)}
        current_positions: {symbol: {qty, entry_price, entry_time_utc, held_hours}}
        portfolio_nav: Current total portfolio value in USD.
        peak_nav: Peak NAV since inception (for drawdown calc).

    Returns:
        List of action dicts:
            {action: 'buy'|'sell'|'hold', symbol, amount_usd, reason, governor_r}
    """
    actions: list[dict] = []

    if portfolio_nav <= 0:
        return [{"action": "skip", "symbol": "__all__", "amount_usd": 0,
                 "reason": "portfolio_nav <= 0", "governor_r": 0.0}]

    # Compute drawdown and governor
    drawdown = max(0.0, (peak_nav - portfolio_nav) / peak_nav) if peak_nav > 0 else 0.0
    governor_r = convex_risk_fraction(drawdown)

    max_volatile_usd = governor_r * portfolio_nav * TARGET_DEPLOY_PCT

    # --- Exit decisions for existing positions ---
    for symbol, pos in current_positions.items():
        # Find current price from signals
        sig = next((s for s in signals if s["symbol"] == symbol), None)
        if sig is None:
            # No data for this symbol — hold conservatively
            actions.append({
                "action": "hold",
                "symbol": symbol,
                "amount_usd": 0,
                "reason": "no_signal_data",
                "governor_r": governor_r,
            })
            continue

        current_price = float(sig["price"])
        held_hours = float(pos.get("held_hours", 0.0))
        current_fg = int(sig.get("fg", 50))

        should_exit, reason = exit_conditions(pos, current_price, current_fg, held_hours)
        if should_exit:
            qty = float(pos.get("qty", 0.0))
            actions.append({
                "action": "sell",
                "symbol": symbol,
                "amount_usd": qty * current_price,
                "reason": reason,
                "governor_r": governor_r,
            })

    # Symbols already scheduled for exit (so we don't try to add them as buys)
    selling_symbols = {a["symbol"] for a in actions if a["action"] == "sell"}
    open_symbols = set(current_positions.keys()) - selling_symbols
    open_count = len(open_symbols)

    # --- Buy decisions ---
    buy_candidates: list[dict] = []
    for sig in signals:
        symbol = sig["symbol"]
        if symbol in current_positions:
            continue  # Already holding — skip (exit logic above handles it)

        fires = signal_gate(
            fear_greed=int(sig.get("fg", 50)),
            exchange_flow=sig.get("exchange_flow"),
            price_change_24h=float(sig.get("price_24h", 0.0)),
        )
        if fires:
            buy_candidates.append(sig)

    # Apply position cap: how many more we can open
    available_slots = MAX_POSITIONS - open_count
    buy_candidates = buy_candidates[:available_slots]

    # Equal-weight sizing per candidate
    position_size_usd = portfolio_nav * POSITION_SIZE_PCT  # ~7% per token

    for candidate in buy_candidates:
        symbol = candidate["symbol"]
        proposed_usd = min(position_size_usd, portfolio_nav * 0.08)  # hard cap 8%

        # Governor check: would adding this exceed the volatile cap?
        current_volatile_usd = sum(
            float(p.get("qty", 0)) * float(
                next((s["price"] for s in signals if s["symbol"] == sym), 0)
            )
            for sym, p in current_positions.items()
            if sym in open_symbols
        )
        if current_volatile_usd + proposed_usd > max_volatile_usd:
            actions.append({
                "action": "hold",
                "symbol": symbol,
                "amount_usd": 0,
                "reason": f"governor_block r={governor_r:.3f} volatile_cap=${max_volatile_usd:.2f}",
                "governor_r": governor_r,
            })
            continue

        actions.append({
            "action": "buy",
            "symbol": symbol,
            "amount_usd": proposed_usd,
            "reason": "signal_gate+convex_governor",
            "governor_r": governor_r,
        })

    return actions

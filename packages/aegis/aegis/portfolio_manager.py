"""Portfolio manager: tracks open positions, peak NAV, drawdown, daily trade count.

Persists state to a simple JSON file in domains/aegis/metrics/portfolio_state.json.
"""
from __future__ import annotations

import json
import logging
import os
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

logger = logging.getLogger(__name__)

_BUILD_ROOT = Path(__file__).parent.parent.parent.parent  # packages/aegis/ -> build/
STATE_PATH = _BUILD_ROOT / "domains" / "aegis" / "metrics" / "portfolio_state.json"


class PortfolioManager:
    """Lightweight in-memory portfolio tracker with optional JSON persistence.

    Tracks:
    - Open positions: {symbol -> {qty, entry_price, entry_time_utc}}
    - Cash balance (USDT equivalent)
    - Peak NAV for drawdown calculation
    - Daily trade count (resets at UTC midnight)
    - Cumulative daily USD spent today

    All price computations use current prices injected at query time —
    no stale internal cache.
    """

    def __init__(self, initial_nav: float = 100.0) -> None:
        self.positions: dict[str, dict] = {}  # {symbol: {qty, entry_price, entry_time_utc}}
        self.cash_usd: float = initial_nav
        self.peak_nav: float = initial_nav
        self.start_capital: float = initial_nav  # competition start NAV for return calc
        self.deposits: list[dict] = []           # [{amount, ts}] for deposit-adjusted returns
        self._equity_log: list[dict] = []  # [{ts, nav}]
        self._daily_trades: int = 0
        self._daily_spent_usd: float = 0.0
        self._trade_date: str = _today_utc()

    # ------------------------------------------------------------------
    # NAV and drawdown
    # ------------------------------------------------------------------

    def nav(self, current_prices: dict[str, float]) -> float:
        """Compute current NAV = cash + sum(qty * price) for all open positions."""
        positions_value = sum(
            pos["qty"] * current_prices.get(sym, pos["entry_price"])
            for sym, pos in self.positions.items()
        )
        return self.cash_usd + positions_value

    def update_peak(self, current_prices: dict[str, float]) -> float:
        """Update and return peak NAV."""
        n = self.nav(current_prices)
        if n > self.peak_nav:
            self.peak_nav = n
        return self.peak_nav

    def drawdown(self, current_prices: dict[str, float]) -> float:
        """Return current drawdown from peak as a positive fraction (0.10 = 10%)."""
        n = self.nav(current_prices)
        if self.peak_nav <= 0:
            return 0.0
        return max(0.0, (self.peak_nav - n) / self.peak_nav)

    def deployed_fraction(self, current_prices: dict[str, float]) -> float:
        """Fraction of NAV currently in open positions (not in cash)."""
        n = self.nav(current_prices)
        if n <= 0:
            return 0.0
        positions_value = sum(
            pos["qty"] * current_prices.get(sym, pos["entry_price"])
            for sym, pos in self.positions.items()
        )
        return positions_value / n

    # ------------------------------------------------------------------
    # Trade lifecycle
    # ------------------------------------------------------------------

    def open_position(
        self,
        symbol: str,
        qty: float,
        entry_price: float,
        spent_usd: float,
        entry_time_utc: str | None = None,
    ) -> None:
        """Record a new long position. Deducts from cash."""
        if entry_time_utc is None:
            entry_time_utc = datetime.now(timezone.utc).isoformat()

        if symbol in self.positions:
            # Average-in (not typical for AEGIS, but handle gracefully)
            existing = self.positions[symbol]
            total_qty = existing["qty"] + qty
            avg_price = (
                (existing["qty"] * existing["entry_price"] + qty * entry_price)
                / total_qty
            )
            self.positions[symbol] = {
                "qty": total_qty,
                "entry_price": avg_price,
                "entry_time_utc": existing["entry_time_utc"],  # keep original entry time
                "held_hours": existing.get("held_hours", 0.0),
            }
        else:
            self.positions[symbol] = {
                "qty": qty,
                "entry_price": entry_price,
                "entry_time_utc": entry_time_utc,
                "held_hours": 0.0,
            }
        self.cash_usd -= spent_usd
        self._record_trade(spent_usd)

    def close_position(self, symbol: str, exit_price: float) -> dict:
        """Close an open position. Returns trade result dict."""
        pos = self.positions.pop(symbol, None)
        if pos is None:
            raise KeyError(f"No open position for {symbol}")
        proceeds = pos["qty"] * exit_price
        pnl_pct = (exit_price - pos["entry_price"]) / pos["entry_price"]
        self.cash_usd += proceeds
        self._record_trade(proceeds)  # SELL leg counts as a trade toward daily round-trip
        logger.info(
            "[PORTFOLIO] Closed %s: entry=%.4f exit=%.4f pnl=%.2f%%",
            symbol, pos["entry_price"], exit_price, pnl_pct * 100,
        )
        return {"symbol": symbol, "pnl_pct": pnl_pct, "proceeds_usd": proceeds}

    def tick_hours(self, hours: float = 1.0) -> None:
        """Advance held_hours for all open positions by the given number of hours."""
        for pos in self.positions.values():
            pos["held_hours"] = pos.get("held_hours", 0.0) + hours

    # ------------------------------------------------------------------
    # Daily trade tracking
    # ------------------------------------------------------------------

    def _record_trade(self, usd: float) -> None:
        today = _today_utc()
        if today != self._trade_date:
            self._daily_trades = 0
            self._daily_spent_usd = 0.0
            self._trade_date = today
        self._daily_trades += 1
        self._daily_spent_usd += usd

    def daily_spent_usd(self) -> float:
        today = _today_utc()
        if today != self._trade_date:
            return 0.0
        return self._daily_spent_usd

    def daily_trade_count(self) -> int:
        today = _today_utc()
        if today != self._trade_date:
            return 0
        return self._daily_trades

    # ------------------------------------------------------------------
    # Equity logging
    # ------------------------------------------------------------------

    def record_deposit(self, amount_usd: float) -> None:
        """Record an external deposit for deposit-adjusted return calculation."""
        self.deposits.append({
            "amount": amount_usd,
            "ts": datetime.now(timezone.utc).isoformat(),
        })
        self.cash_usd += amount_usd
        logger.info("[PORTFOLIO] Deposit recorded: $%.2f", amount_usd)

    def competition_return(self, current_prices: dict[str, float]) -> float:
        """Return competition-adjusted return fraction.

        Formula: (nav - sum_deposits) / start_capital
        Matches competition engine's deposit-adjusted scoring.
        """
        total_deposits = sum(d["amount"] for d in self.deposits)
        current_nav = self.nav(current_prices)
        if self.start_capital <= 0:
            return 0.0
        return (current_nav - total_deposits) / self.start_capital

    def log_equity(self, current_prices: dict[str, float]) -> None:
        """Append a timestamped equity snapshot."""
        self._equity_log.append({
            "ts": datetime.now(timezone.utc).isoformat(),
            "nav": self.nav(current_prices),
        })

    def max_drawdown(self) -> float:
        """Max drawdown across the equity log."""
        if len(self._equity_log) < 2:
            return 0.0
        navs = [e["nav"] for e in self._equity_log]
        peak = navs[0]
        max_dd = 0.0
        for n in navs:
            if n > peak:
                peak = n
            dd = (peak - n) / peak if peak > 0 else 0.0
            max_dd = max(max_dd, dd)
        return max_dd

    # ------------------------------------------------------------------
    # Persistence
    # ------------------------------------------------------------------

    def save(self, path: Path = STATE_PATH) -> None:
        """Persist portfolio state to JSON."""
        path.parent.mkdir(parents=True, exist_ok=True)
        state = {
            "positions": self.positions,
            "cash_usd": self.cash_usd,
            "peak_nav": self.peak_nav,
            "start_capital": self.start_capital,
            "deposits": self.deposits,
            "equity_log": self._equity_log[-240:],  # Keep last 240 hours
            "daily_trades": self._daily_trades,
            "daily_spent_usd": self._daily_spent_usd,
            "trade_date": self._trade_date,
        }
        with open(path, "w") as f:
            json.dump(state, f, indent=2)

    @classmethod
    def load(cls, path: Path = STATE_PATH, initial_nav: float = 100.0) -> "PortfolioManager":
        """Load portfolio state from JSON, or create fresh if file not found."""
        pm = cls(initial_nav=initial_nav)
        if not path.exists():
            return pm
        try:
            with open(path) as f:
                state = json.load(f)
            pm.positions = state.get("positions", {})
            pm.cash_usd = state.get("cash_usd", initial_nav)
            pm.peak_nav = state.get("peak_nav", initial_nav)
            pm.start_capital = state.get("start_capital", state.get("cash_usd", initial_nav))
            pm.deposits = state.get("deposits", [])
            pm._equity_log = state.get("equity_log", [])
            pm._daily_trades = state.get("daily_trades", 0)
            pm._daily_spent_usd = state.get("daily_spent_usd", 0.0)
            pm._trade_date = state.get("trade_date", _today_utc())
        except (json.JSONDecodeError, KeyError) as exc:
            logger.warning("[PORTFOLIO] Could not load state from %s: %s. Starting fresh.", path, exc)
        return pm


def _today_utc() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%d")

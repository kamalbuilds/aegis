"""AEGIS entrypoint.

Usage:
    python -m aegis.run --paper          # Dry-run: real CMC data, no trades signed
    python -m aegis.run --live           # Live mode (requires all env vars + wallet)

Paper mode:
    - Reads real CMC Fear & Greed and price quotes
    - Applies full AEGIS strategy + guardrails
    - Prints the TWAK swap calls it WOULD make (dry_run=True — never signs)
    - Logs decisions to domains/aegis/metrics/decisions.jsonl
"""
from __future__ import annotations

import argparse
import json
import logging
import os
import sys
from datetime import datetime, timezone
from pathlib import Path

# ---------------------------------------------------------------------------
# Bootstrap: load .env from build root before any shared imports
# ---------------------------------------------------------------------------
_BUILD_ROOT = Path(__file__).parent.parent.parent.parent
_ENV_FILE = _BUILD_ROOT / ".env"
if _ENV_FILE.exists():
    try:
        from dotenv import load_dotenv
        load_dotenv(_ENV_FILE)
    except ImportError:
        # dotenv not available, try to parse manually
        with open(_ENV_FILE) as _f:
            for _line in _f:
                _line = _line.strip()
                if _line and not _line.startswith("#") and "=" in _line:
                    _k, _, _v = _line.partition("=")
                    os.environ.setdefault(_k.strip(), _v.strip())

# ---------------------------------------------------------------------------
# Optional shared imports
# ---------------------------------------------------------------------------
try:
    from shared.config import load_env as _shared_load_env  # type: ignore[import]
    _settings = _shared_load_env()
except ImportError:
    _settings = None

try:
    from shared.logbook import log_decision as _shared_log  # type: ignore[import]
except ImportError:
    _shared_log = None  # type: ignore[assignment]

try:
    from shared.twak import TwakExecutor as _TwakExecutor  # type: ignore[import]
except ImportError:
    _TwakExecutor = None  # type: ignore[assignment]

try:
    from shared.onchain import live_nav as _live_nav  # type: ignore[import]
    _ONCHAIN_OK = True
except ImportError:
    _live_nav = None  # type: ignore[assignment]
    _ONCHAIN_OK = False

# ---------------------------------------------------------------------------
# AEGIS modules
# ---------------------------------------------------------------------------
from aegis.config import (
    AegisEnvSettings,
    DECISIONS_LOG_PATH,
    load_eligible_tokens,
)
from aegis.signal_engine import SignalEngine
from aegis.strategy import compute_target_positions, convex_risk_fraction
from aegis.portfolio_manager import PortfolioManager
from aegis.trade_decision import apply_guardrails, format_twak_command

logging.basicConfig(
    level=logging.INFO,
    format="[%(levelname)s] %(message)s",
    stream=sys.stdout,
)
logger = logging.getLogger(__name__)


# ---------------------------------------------------------------------------
# Decision logging
# ---------------------------------------------------------------------------

def log_decision_local(decision: dict) -> None:
    """Append decision to decisions.jsonl (fallback when shared.logbook not available)."""
    DECISIONS_LOG_PATH.parent.mkdir(parents=True, exist_ok=True)
    with open(DECISIONS_LOG_PATH, "a") as f:
        f.write(json.dumps(decision) + "\n")


def log_decision(decision: dict) -> None:
    """Log decision via shared.logbook if available, otherwise write locally."""
    if _shared_log is not None:
        _shared_log("aegis", decision)
    else:
        log_decision_local(decision)


# ---------------------------------------------------------------------------
# Paper mode runner
# ---------------------------------------------------------------------------

def run_paper(initial_nav: float = 100.0, dry_run: bool = True, profile: str = "main") -> None:
    ts_now = datetime.now(timezone.utc).isoformat(timespec="seconds")
    mode_label = "Paper Mode" if dry_run else "LIVE Mode"
    print(f"\n=== AEGIS {mode_label} — {ts_now} ===")

    # 1. Load env settings
    try:
        env = AegisEnvSettings.from_env()
    except EnvironmentError as exc:
        print(f"\n[ERROR] {exc}")
        sys.exit(1)

    # 2. Load universe
    try:
        universe = load_eligible_tokens()
        eligible_symbols = set(universe.keys())
    except FileNotFoundError as exc:
        print(f"[ERROR] Could not load universe.json: {exc}")
        sys.exit(1)

    # Filter to non-stablecoin tradeable tokens for scanning
    stables = {"USDT", "USDC", "USD1", "FDUSD", "BUSD", "DAI"}
    scan_symbols = [s for s in eligible_symbols if s not in stables]

    print(f"[UNIVERSE] {len(eligible_symbols)} eligible tokens, {len(scan_symbols)} scanned for signals")

    # 3. Fetch signals
    engine = SignalEngine(api_key=env.cmc_api_key, settings=_settings)

    try:
        fg, signals = engine.build_signals(scan_symbols)
    except Exception as exc:
        print(f"[ERROR] CMC fetch failed: {exc}")
        sys.exit(1)

    print(f"[CMC] Fear & Greed Index: {fg}")
    print(f"[SIGNAL SCAN] {len(signals)} tokens returned from CMC")

    # BTC/BNB reference prices (informational)
    ref_pairs = ["BTC", "BNB"]
    ref_data = {s["symbol"]: s for s in signals if s["symbol"] in ref_pairs}
    for sym in ref_pairs:
        if sym in ref_data:
            s = ref_data[sym]
            print(f"[CMC] {sym} 24h: {s['price_24h']*100:+.1f}%  Price: ${s['price']:,.2f}")

    # 4. Load portfolio state
    pm = PortfolioManager.load(initial_nav=initial_nav)
    current_prices = {s["symbol"]: s["price"] for s in signals}
    nav = pm.nav(current_prices)

    # 4b. Fetch live on-chain NAV when in live mode and wallet address is configured
    if not dry_run and _ONCHAIN_OK and _live_nav is not None and _settings:
        _wallet = getattr(_settings, "agent_wallet_address", "")
        _rpc_url = getattr(_settings, "bsc_rpc_url", "")
        if _wallet and _rpc_url:
            try:
                from shared.cmc import CMCClient
                _cmc_client = CMCClient(env.cmc_api_key)
                _nav_result = _live_nav(_wallet, _rpc_url, _cmc_client)
                nav = float(_nav_result.total_usd)
                print(f"[LIVE NAV] on-chain NAV=${nav:.2f} from {len(_nav_result.positions)} positions")
            except Exception as _nav_exc:
                print(f"[LIVE NAV] Failed, using portfolio state: {_nav_exc}")
    peak_nav = pm.update_peak(current_prices)
    drawdown = pm.drawdown(current_prices)
    governor_r = convex_risk_fraction(drawdown)
    max_volatile_usd = governor_r * nav * 0.70

    # 5. Compute target positions
    actions = compute_target_positions(
        signals=signals,
        current_positions=pm.positions,
        portfolio_nav=nav,
        peak_nav=peak_nav,
    )

    # 6. Apply guardrails
    approved, rejected = apply_guardrails(
        proposed_actions=actions,
        portfolio_nav=nav,
        daily_spent_usd=pm.daily_spent_usd(),
        eligible_symbols=eligible_symbols,
    )

    # 7. Print signal table
    print("\n" + "-" * 95)
    print(f"{'Token':<10} | {'F&G':>3} | {'24h%':>6} | {'OutflowR':>8} | {'Signal':>6} | {'Action':<8} | {'$USD':>7} | Reason")
    print("-" * 95)

    # Build a quick lookup for the signal data per symbol
    sig_map = {s["symbol"]: s for s in signals}
    action_map = {a["symbol"]: a for a in actions}

    reported_symbols = set()
    for decision in approved + rejected:
        p = decision.proposal
        if p.symbol in reported_symbols:
            continue
        reported_symbols.add(p.symbol)

        sig = sig_map.get(p.symbol, {})
        fg_val = int(sig.get("fg", fg))
        price_24h = sig.get("price_24h", 0.0)
        flow = sig.get("exchange_flow") or {}
        outflow_r = flow.get("outflow_7d_ratio", float("nan"))
        outflow_str = f"{outflow_r:.1f}x" if outflow_r == outflow_r else "N/A"

        from aegis.strategy import signal_gate
        fires = signal_gate(fg_val, sig.get("exchange_flow"), price_24h)
        signal_str = "FIRE" if fires else "MISS"

        amount_str = f"${p.amount_usd:.2f}" if p.amount_usd > 0 else "-"
        reason_str = p.reason[:35] if not decision.approved else p.reason[:35]
        if not decision.approved:
            reason_str = f"REJECTED: {decision.rejection_reason}"[:35]

        print(
            f"{p.symbol:<10} | {fg_val:>3} | {price_24h*100:>+5.1f}% | {outflow_str:>8} | "
            f"{signal_str:>6} | {p.action:<8} | {amount_str:>7} | {reason_str}"
        )

    if not approved and not rejected:
        print("(no tokens with active positions or buy signals this cycle)")

    print("-" * 95)

    # 8. Governor summary
    print(
        f"\n[GOVERNOR] Peak NAV=${peak_nav:.2f} | Current=${nav:.2f} | "
        f"DD={drawdown*100:.1f}% | r(DD)={governor_r:.3f} | "
        f"Max volatile: ${max_volatile_usd:.2f}"
    )
    buy_approved = [d for d in approved if d.proposal.action == "buy"]
    print(
        f"[GUARDRAILS] {len(buy_approved)} buys approved / "
        f"{sum(1 for d in rejected if d.proposal.action == 'buy')} rejected"
    )

    # 9. Mandatory 1 round-trip/day enforcement
    # NOTE: For production competition use 'python -m aegis.loop --live' which
    # enforces the mandatory round-trip atomically. This run.py is for debugging.
    daily_trades = pm.daily_trade_count()

    # 10. TWAK swap execution (dry-run prints; live signs via shared.twak)
    trade_decisions = [d for d in approved if d.proposal.action in ("buy", "sell")]

    if daily_trades < 2:
        print(
            f"[MANDATORY] Only {daily_trades} trade(s) today (need 2 for a round-trip). "
            "Per PRD: agent requires 1 buy + 1 sell per UTC day minimum. "
            "PRODUCTION USE: 'python -m aegis.loop --live' enforces this automatically."
        )
        # In dry_run (paper) mode we still simulate the mandatory round-trip
        if not dry_run or (dry_run and not buy_approved and not trade_decisions):
            print(
                "[MANDATORY] For forced round-trip execution use the daemon: "
                "python -m aegis.loop --live --once"
            )
    if dry_run:
        print("\n=== DRY RUN TWAK CALLS (would execute in --live mode) ===")
        if trade_decisions:
            for d in trade_decisions:
                print(format_twak_command(d))
        else:
            print("# No signals fired this cycle — no TWAK calls")
            print("# Example format: twak swap 5.00 USDT <SYMBOL> --chain bsc --slippage 1.5 --json  # DRY RUN")
    else:
        print("\n=== LIVE TWAK EXECUTION (self-custody local signing) ===")
        executor = _TwakExecutor(_settings, profile=profile)  # shared.twak.TwakExecutor
        if trade_decisions:
            for d in trade_decisions:
                p = d.proposal
                # AEGIS holds the USDT quote asset as cash; buy = USDT->token, sell = token->USDT
                sell, buy = ("USDT", p.symbol) if p.action == "buy" else (p.symbol, "USDT")
                print(format_twak_command(d).replace("# DRY RUN", "# LIVE"))
                result = executor.swap(
                    sell=sell,
                    buy=buy,
                    amount=p.amount_usd,
                    slippage=1.5,
                    dry_run=False,
                )
                tx = getattr(result, "tx_hash", None) or getattr(result, "txHash", None)
                print(f"  -> submitted: {tx}")
        else:
            print("# No signals fired this cycle — no TWAK calls")

    # 11. Log decisions
    cycle_decision = {
        "ts": ts_now,
        "fear_greed": fg,
        "nav_usd": round(nav, 4),
        "peak_nav_usd": round(peak_nav, 4),
        "drawdown_pct": round(drawdown * 100, 3),
        "governor_r": round(governor_r, 4),
        "signals_scanned": len(signals),
        "actions": [
            {
                "symbol": d.proposal.symbol,
                "action": d.proposal.action,
                "amount_usd": round(d.proposal.amount_usd, 4),
                "approved": d.approved,
                "reason": d.proposal.reason,
                "rejection": d.rejection_reason,
            }
            for d in approved + rejected
        ],
    }
    log_decision(cycle_decision)
    print(f"\n=== DECISIONS LOGGED to {DECISIONS_LOG_PATH} ===")

    # Save portfolio state
    pm.save()


# ---------------------------------------------------------------------------
# Live mode (structural hook — actual signing requires wallet + full shared lib)
# ---------------------------------------------------------------------------

def run_live(profile: str = "main") -> None:
    """Live execution mode. All trades route through TWAK (swap call with dry_run=False).

    Requires:
        CMC_API_KEY, TW_ACCESS_ID, TW_HMAC_SECRET, BSC_RPC_URL, AGENT_WALLET_ADDRESS
        all set in build/.env AND shared/* modules fully implemented.
    """
    if _TwakExecutor is None:
        print("[ERROR] shared.twak not available. Cannot run in live mode.")
        print("        Implement packages/shared/twak.py first.")
        sys.exit(1)
    if _settings is None:
        print("[ERROR] shared.config.load_env() not available. Cannot run in live mode.")
        sys.exit(1)

    print(f"[LIVE] Live mode: TWAK executor wired (profile={profile}). Trades will be signed locally and submitted.")
    # Same signal + guardrail pipeline as paper mode, but swaps route through
    # shared.twak.TwakExecutor.swap(..., dry_run=False) for real self-custody signing.
    run_paper(dry_run=False, profile=profile)


# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------

def main() -> None:
    parser = argparse.ArgumentParser(
        prog="aegis",
        description="AEGIS autonomous spot trading agent (BNB Hack)",
    )
    parser.add_argument(
        "--paper",
        action="store_true",
        help="Paper mode: real CMC data, print decisions, never sign trades (default)",
    )
    parser.add_argument(
        "--live",
        action="store_true",
        help="Live mode: execute approved trades via TWAK (requires full shared lib + wallet)",
    )
    parser.add_argument(
        "--nav",
        type=float,
        default=100.0,
        help="Initial portfolio NAV in USD for a fresh state (default: 100.0)",
    )
    parser.add_argument(
        "--profile",
        default="main",
        help="TWAK wallet profile (default: main) — sets HOME to twak-profiles/<profile>",
    )
    args = parser.parse_args()

    if args.live:
        run_live(profile=args.profile)
    else:
        # Default to paper mode
        run_paper(initial_nav=args.nav)


if __name__ == "__main__":
    main()

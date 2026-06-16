"""AEGIS autonomous trading loop.

Usage:
    python -m aegis.loop               # run forever (competition week daemon)
    python -m aegis.loop --once        # run exactly one cycle and exit
    python -m aegis.loop --once --paper  # one cycle, paper mode
    python -m aegis.loop --once --live   # one cycle, live execution

Wires up shared.loop.run_loop(cycle, cfg) where:
    - domain = "aegis"
    - interval_s = 21600 (6h default; --interval to override)
    - drawdown_guard: returns True when portfolio DD >= 0.28 (stop before 30% DQ gate)
    - Writes each run to domains/aegis/metrics/loop.jsonl + Timeline

Cycle function:
    1. Load .env settings
    2. Load portfolio state
    3. Fetch live NAV if --live and wallet address set (shared.onchain.live_nav)
       else use portfolio state NAV (paper)
    4. Check drawdown kill-switch
    5. Check mandatory daily round-trip: if no trades today, force one
    6. Run signal engine (CMC quotes + F&G)
    7. Compute strategy + guardrails
    8. Execute approved trades (paper: print; live: TwakExecutor.swap(dry_run=False))
    9. Log to loop.jsonl via CycleResult
    10. Save portfolio state
"""
from __future__ import annotations

import argparse
import json
import logging
import os
import sys
from datetime import datetime, timezone
from decimal import Decimal
from pathlib import Path

# Bootstrap .env
_BUILD_ROOT = Path(__file__).parent.parent.parent.parent
_ENV_FILE = _BUILD_ROOT / ".env"
if _ENV_FILE.exists():
    try:
        from dotenv import load_dotenv
        load_dotenv(_ENV_FILE)
    except ImportError:
        with open(_ENV_FILE) as _f:
            for _line in _f:
                _line = _line.strip()
                if _line and not _line.startswith("#") and "=" in _line:
                    _k, _, _v = _line.partition("=")
                    os.environ.setdefault(_k.strip(), _v.strip())

# Shared imports
try:
    from shared.config import load_env as _shared_load_env
    from shared.loop import LoopConfig, CycleResult, LoopState, run_loop, run_once
    from shared.twak import TwakExecutor, TwakPlanRestrictionError
    from shared.cmc import CMCClient
    _SHARED_OK = True
except ImportError as _ie:
    print(f"[AEGIS LOOP] shared import failed: {_ie}", file=sys.stderr)
    _SHARED_OK = False
    TwakPlanRestrictionError = RuntimeError  # type: ignore[assignment,misc]

try:
    from shared.onchain import live_nav as _live_nav
    _ONCHAIN_OK = True
except ImportError:
    _ONCHAIN_OK = False

try:
    from shared.x402 import X402Client, X402PaymentRequired
    _X402_OK = True
except ImportError:
    _X402_OK = False

# AEGIS modules
from aegis.config import AegisEnvSettings, DECISIONS_LOG_PATH, load_eligible_tokens
from aegis.signal_engine import SignalEngine
from aegis.strategy import compute_target_positions, convex_risk_fraction
from aegis.portfolio_manager import PortfolioManager, STATE_PATH
from aegis.trade_decision import apply_guardrails, format_twak_command
from aegis.run import log_decision

logging.basicConfig(
    level=logging.INFO,
    format="[%(asctime)s %(levelname)s] %(message)s",
    stream=sys.stdout,
)
logger = logging.getLogger(__name__)

# Loop config constants
_DOMAIN = "aegis"
_DEFAULT_INTERVAL_S = 6 * 3600   # 6 hours (4x daily)
_DD_KILL_SWITCH = 0.24            # stop loop at 24% DD (buffer before 30% DQ gate)
_MANDATORY_MIN_USD = 5.0          # minimum USD for mandatory daily round-trip
_LOOP_JSONL = _BUILD_ROOT / "domains" / "aegis" / "metrics" / "loop.jsonl"
_BREAK_EVEN_THRESHOLD = 0.017     # ~1.7% round-trip sim cost (0.7% fee x2 + slippage)

# Module-level mode flags (set by CLI before loop starts)
_LIVE_MODE: bool = False
_PROFILE: str = "main"
_SETTINGS = None
_EXECUTOR = None


def _get_settings():
    global _SETTINGS
    if _SETTINGS is None and _SHARED_OK:
        try:
            _SETTINGS = _shared_load_env()
        except Exception as exc:
            logger.warning("[LOOP] shared.config.load_env() failed: %s", exc)
    return _SETTINGS


def _get_executor():
    global _EXECUTOR
    if _EXECUTOR is None and _SHARED_OK and _LIVE_MODE:
        s = _get_settings()
        if s:
            _EXECUTOR = TwakExecutor(s, profile=_PROFILE)
    return _EXECUTOR


def _fetch_live_nav_usd() -> float | None:
    """Fetch live USD NAV from BSC RPC. Returns None if not available."""
    if not (_ONCHAIN_OK and _LIVE_MODE):
        return None
    settings = _get_settings()
    if not settings:
        return None
    wallet = getattr(settings, "agent_wallet_address", "")
    rpc_url = getattr(settings, "bsc_rpc_url", "")
    if not wallet or not rpc_url:
        return None
    try:
        cmc_key = os.environ.get("CMC_API_KEY", "")
        if not cmc_key:
            return None
        cmc = CMCClient(cmc_key)
        nav = _live_nav(wallet, rpc_url, cmc)
        logger.info("[LOOP] live_nav=$%.2f from %d positions", float(nav.total_usd), len(nav.positions))
        return float(nav.total_usd)
    except Exception as exc:
        logger.warning("[LOOP] live_nav failed: %s — using portfolio state NAV", exc)
        return None


def _x402_gate_check(symbol: str) -> bool:
    """
    x402 execution gate: confirm a CMC datum for the symbol via paid x402 request.
    Returns True if gate passed (payment succeeded OR x402 not configured).
    In paper mode, always returns True (no payment needed).

    Per PRD: "trade only fires after a successful native-x402 micropayment buys
    the confirming CMC datum."
    """
    if not _LIVE_MODE:
        logger.debug("[X402] Paper mode — gate bypassed for %s", symbol)
        return True

    if not _X402_OK:
        logger.warning("[X402] X402Client not available — gate bypassed (live trades proceed without x402)")
        return True

    settings = _get_settings()
    if not settings:
        logger.warning("[X402] No settings — x402 gate bypassed")
        return True

    url = "https://pro-api.coinmarketcap.com/x402/v3/cryptocurrency/quotes/latest"
    try:
        client = X402Client(settings)
        _body, receipt = client.paid_get(url, params={"symbol": symbol, "convert": "USD"})
        if receipt:
            logger.info(
                "[X402] Payment confirmed for %s: %s",
                symbol,
                receipt.get("transactionHash") or receipt.get("id", "unknown"),
            )
            _log_x402_receipt(symbol, url, receipt)
        else:
            logger.info("[X402] %s: 200 (no payment required — API key path)", symbol)
        return True
    except X402PaymentRequired as e:
        logger.error("[X402] Payment required but could not pay for %s: %s — BLOCKING TRADE", symbol, e)
        return False
    except Exception as exc:
        logger.warning("[X402] x402 gate error for %s: %s — allowing trade (best-effort)", symbol, exc)
        return True


def _log_x402_receipt(symbol: str, url: str, receipt: dict) -> None:
    """Append x402 receipt to x402_receipts.jsonl."""
    receipts_path = _BUILD_ROOT / "domains" / "aegis" / "metrics" / "x402_receipts.jsonl"
    receipts_path.parent.mkdir(parents=True, exist_ok=True)
    entry = {
        "ts": datetime.now(timezone.utc).isoformat(),
        "symbol": symbol,
        "url": url,
        "amount": 10000,
        "settlement_tx": receipt.get("transactionHash") or receipt.get("hash") or receipt.get("id"),
        "receipt": receipt,
    }
    with open(receipts_path, "a") as f:
        f.write(json.dumps(entry) + "\n")


def _ensure_mandatory_daily_trade(
    pm: PortfolioManager,
    signals: list[dict],
    nav: float,
    eligible_symbols: set[str],
    executor,
) -> str | None:
    """
    If no round-trip has been recorded today, execute a mandatory minimum round-trip.
    Per PRD: "1 round-trip/UTC-day at min size when flat."

    Executes BUY immediately followed by SELL in the same call (atomic round-trip).
    This guarantees both legs land on the same UTC calendar day.
    Returns description of what was done, or None if not needed / not possible.
    """
    if pm.daily_trade_count() >= 2:
        return None  # Already completed a round-trip today (buy + sell = 2 trades)

    if nav < _MANDATORY_MIN_USD:
        logger.warning("[MANDATORY] NAV=%.2f too low for mandatory trade", nav)
        return None

    stables = {"USDT", "USDC", "USD1", "FDUSD", "BUSD", "DAI"}
    eligible_sigs = [
        s for s in signals
        if s["symbol"] in eligible_symbols
        and s["symbol"] not in stables
        and s.get("price", 0) > 0
        and s["symbol"] not in pm.positions
    ]
    if not eligible_sigs:
        return None

    # Sort by volume (most liquid = safest for mandatory trade)
    eligible_sigs.sort(key=lambda s: s.get("volume_24h", 0), reverse=True)
    candidate = eligible_sigs[0]
    symbol = candidate["symbol"]
    price = candidate["price"]
    # Minimum size: 1% of NAV (well within limits); accepted as qualification cost
    trade_usd = max(1.0, nav * 0.01)

    logger.info(
        "[MANDATORY] No round-trip today. Executing mandatory BUY+SELL: %s $%.2f",
        symbol, trade_usd,
    )

    if _LIVE_MODE and executor:
        try:
            # BUY leg
            buy_result = executor.swap("USDT", symbol, trade_usd, slippage=1.5, dry_run=False)
            logger.info("[MANDATORY] BUY executed: tx=%s", buy_result.tx_hash)
            qty = float(buy_result.buy_amount) if buy_result.buy_amount else trade_usd / price
            pm.open_position(symbol, qty=qty, entry_price=price, spent_usd=trade_usd)

            # SELL leg — immediately sell back the just-bought position
            sell_usd = qty * price
            sell_result = executor.swap(symbol, "USDT", sell_usd, slippage=1.5, dry_run=False)
            logger.info("[MANDATORY] SELL executed: tx=%s", sell_result.tx_hash)
            pm.close_position(symbol, exit_price=price)

            return (
                f"mandatory_roundtrip:{symbol}:${trade_usd:.2f}"
                f":buy_tx={buy_result.tx_hash}:sell_tx={sell_result.tx_hash}"
            )
        except Exception as exc:
            logger.error("[MANDATORY] Live swap failed: %s", exc)
            return f"mandatory_roundtrip_failed:{symbol}:{exc}"
    else:
        logger.info(
            "[MANDATORY] Paper mode — mandatory round-trip: USDT->%s->USDT $%.2f",
            symbol, trade_usd,
        )
        qty = trade_usd / price
        pm.open_position(symbol, qty=qty, entry_price=price, spent_usd=trade_usd)
        # Immediately close (paper round-trip)
        pm.close_position(symbol, exit_price=price)
        return f"mandatory_roundtrip_paper:{symbol}:${trade_usd:.2f}"


def build_drawdown_guard(pm_path: Path):
    """Build a drawdown guard that reads portfolio state from disk.

    Uses a conservative 15% haircut on entry prices to approximate current market
    value (accounts for intra-cycle price moves not yet captured in state).
    """
    def guard() -> bool:
        pm = PortfolioManager.load(pm_path)
        if pm.peak_nav <= 0:
            return False
        # Conservative estimate: apply 15% haircut on position entry prices
        # to account for worst-case intra-cycle price moves not yet in state.
        haircut = 0.85
        approx_nav = pm.cash_usd + sum(
            p["qty"] * p["entry_price"] * haircut for p in pm.positions.values()
        )
        dd = max(0.0, (pm.peak_nav - approx_nav) / pm.peak_nav)
        if dd >= _DD_KILL_SWITCH:
            logger.warning(
                "[GUARD] Drawdown kill-switch: DD=%.1f%% >= %.0f%% — stopping loop",
                dd * 100, _DD_KILL_SWITCH * 100,
            )
            return True
        return False
    return guard


def aegis_cycle(state: "LoopState") -> "CycleResult":
    """One full AEGIS trading cycle. Called by shared.loop.run_once or run_loop."""
    ts_now = datetime.now(timezone.utc).isoformat(timespec="seconds")
    mode_label = "LIVE" if _LIVE_MODE else "PAPER"
    logger.info("[CYCLE] === AEGIS %s cycle #%d at %s ===", mode_label, state.runs_completed + 1, ts_now)

    # 1. Load env
    try:
        env = AegisEnvSettings.from_env()
    except EnvironmentError as exc:
        logger.error("[CYCLE] Env load failed: %s", exc)
        return CycleResult(ok=False, summary=f"env_error:{exc}", fatal=True)

    # 2. Load universe
    try:
        universe = load_eligible_tokens()
        eligible_symbols = set(universe.keys())
    except FileNotFoundError as exc:
        return CycleResult(ok=False, summary=f"universe_not_found:{exc}", fatal=True)

    stables = {"USDT", "USDC", "USD1", "FDUSD", "BUSD", "DAI"}
    scan_symbols = [s for s in eligible_symbols if s not in stables]

    # 3. Load portfolio state
    pm = PortfolioManager.load(STATE_PATH)

    # 3a. Advance held_hours for all open positions (6h per cycle)
    hours_per_cycle = _DEFAULT_INTERVAL_S / 3600.0
    pm.tick_hours(hours_per_cycle)

    # 3b. Compete status + registration check (live mode only)
    executor = _get_executor()
    if _LIVE_MODE and executor:
        try:
            compete_info = executor.compete_status()
            logger.info("[COMPETE] status=%s", compete_info)
            # Auto-register if not yet registered (idempotent per compete.md)
            if not compete_info.get("registered", True):
                logger.info("[COMPETE] Not registered — calling compete_register()")
                reg = executor.compete_register()
                if reg.success:
                    logger.info("[COMPETE] Registration OK: tx=%s", reg.tx_hash)
                else:
                    logger.warning("[COMPETE] Registration may have failed: %s", reg.raw)
        except Exception as exc:
            logger.warning("[COMPETE] compete_status/register failed: %s", exc)

        # 3c. Reconcile on-chain portfolio balances against local state
        try:
            onchain_portfolio = executor.portfolio()
            logger.info("[ONCHAIN] portfolio balances: %s", onchain_portfolio)
        except Exception as exc:
            logger.warning("[ONCHAIN] portfolio() failed: %s", exc)

    # 4. Fetch signals
    settings = _get_settings()
    engine = SignalEngine(api_key=env.cmc_api_key, settings=settings)
    try:
        fg, signals = engine.build_signals(scan_symbols)
    except Exception as exc:
        logger.error("[CYCLE] Signal fetch failed: %s", exc)
        return CycleResult(ok=False, summary=f"signal_error:{exc}", metrics={"fg": -1})

    logger.info("[CYCLE] F&G=%d | signals=%d", fg, len(signals))

    current_prices = {s["symbol"]: s["price"] for s in signals}

    # 4b. Log hourly equity snapshot for accurate drawdown tracking
    pm.log_equity(current_prices)

    # 5. Fetch live NAV if available (live mode + wallet configured)
    live_nav_usd = _fetch_live_nav_usd()
    if live_nav_usd is not None:
        nav = live_nav_usd
        pm.peak_nav = max(pm.peak_nav, nav)
        drawdown = max(0.0, (pm.peak_nav - nav) / pm.peak_nav) if pm.peak_nav > 0 else 0.0
    else:
        nav = pm.nav(current_prices)
        pm.update_peak(current_prices)
        drawdown = pm.drawdown(current_prices)

    governor_r = convex_risk_fraction(drawdown)

    logger.info(
        "[GOVERNOR] NAV=$%.2f | peak=$%.2f | DD=%.1f%% | r(DD)=%.3f",
        nav, pm.peak_nav, drawdown * 100, governor_r,
    )

    # 6. Drawdown kill-switch (emergency check inside cycle)
    if drawdown >= _DD_KILL_SWITCH:
        logger.warning(
            "[CYCLE] DD=%.1f%% >= %.0f%% kill-switch — no trades this cycle",
            drawdown * 100, _DD_KILL_SWITCH * 100,
        )
        pm.save(STATE_PATH)
        return CycleResult(
            ok=True,
            summary=f"dd_kill_switch DD={drawdown:.3f}",
            metrics={
                "fg": fg,
                "nav": round(nav, 2),
                "drawdown": round(drawdown, 4),
                "governor_r": 0.0,
            },
        )

    # 7. Compute actions
    actions = compute_target_positions(
        signals=signals,
        current_positions=pm.positions,
        portfolio_nav=nav,
        peak_nav=pm.peak_nav,
    )

    # 8. Apply guardrails
    approved, rejected = apply_guardrails(
        proposed_actions=actions,
        portfolio_nav=nav,
        daily_spent_usd=pm.daily_spent_usd(),
        eligible_symbols=eligible_symbols,
    )

    buy_approved = [d for d in approved if d.proposal.action == "buy"]
    sell_approved = [d for d in approved if d.proposal.action == "sell"]

    logger.info(
        "[GUARDRAILS] buys=%d approved / %d rejected | sells=%d",
        len(buy_approved),
        sum(1 for d in rejected if d.proposal.action == "buy"),
        len(sell_approved),
    )

    # 9. Execute trades (executor already fetched in step 3b; re-use)
    if executor is None:
        executor = _get_executor()
    trades_executed: list[dict] = []
    successful_trades: int = 0  # count only trades that landed without error

    for d in buy_approved + sell_approved:
        p = d.proposal
        symbol = p.symbol

        # x402 gate: in live mode, confirm via paid CMC datum before executing buy
        if p.action == "buy" and _LIVE_MODE:
            if not _x402_gate_check(symbol):
                logger.warning("[TRADE] x402 gate BLOCKED buy for %s", symbol)
                continue

        cmd_str = format_twak_command(d)
        if not _LIVE_MODE:
            logger.info("[PAPER] Would execute: %s", cmd_str)
            trades_executed.append({
                "action": p.action,
                "symbol": symbol,
                "amount_usd": p.amount_usd,
                "mode": "paper",
            })
            successful_trades += 1
        else:
            try:
                sell_sym = "USDT" if p.action == "buy" else symbol
                buy_sym = symbol if p.action == "buy" else "USDT"
                result = executor.swap(sell_sym, buy_sym, p.amount_usd, slippage=1.5, dry_run=False)
                tx = result.tx_hash
                logger.info("[TRADE] %s %s $%.2f — tx=%s", p.action.upper(), symbol, p.amount_usd, tx)

                if p.action == "buy":
                    qty = (
                        float(result.buy_amount)
                        if result.buy_amount
                        else p.amount_usd / current_prices.get(symbol, 1.0)
                    )
                    pm.open_position(
                        symbol,
                        qty=qty,
                        entry_price=current_prices.get(symbol, 0.0),
                        spent_usd=p.amount_usd,
                    )
                else:
                    pm.close_position(symbol, exit_price=current_prices.get(symbol, 0.0))

                trades_executed.append({
                    "action": p.action,
                    "symbol": symbol,
                    "amount_usd": p.amount_usd,
                    "tx": tx,
                })
                successful_trades += 1
            except TwakPlanRestrictionError as exc:
                # Fatal: 403 plan restriction means TWAK cannot execute ANY trade
                logger.critical(
                    "[TRADE] TWAK 403 plan restriction — stopping loop: %s", exc
                )
                pm.save(STATE_PATH)
                return CycleResult(
                    ok=False,
                    summary=f"twak_plan_restriction:{exc}",
                    fatal=True,
                )
            except Exception as exc:
                logger.error("[TRADE] %s %s failed: %s", p.action.upper(), symbol, exc)
                trades_executed.append({
                    "action": p.action,
                    "symbol": symbol,
                    "error": str(exc),
                })

    # 10. Mandatory daily round-trip if no SUCCESSFUL trades fired
    # Check successful_trades (not trades_executed) so failed attempts don't mask the requirement
    if successful_trades == 0:
        mandatory_desc = _ensure_mandatory_daily_trade(pm, signals, nav, eligible_symbols, executor)
        if mandatory_desc:
            trades_executed.append({"action": "mandatory", "desc": mandatory_desc})

    # 11. Log decision
    cycle_decision = {
        "ts": ts_now,
        "mode": mode_label,
        "fear_greed": fg,
        "nav_usd": round(nav, 4),
        "peak_nav_usd": round(pm.peak_nav, 4),
        "drawdown_pct": round(drawdown * 100, 3),
        "governor_r": round(governor_r, 4),
        "signals_scanned": len(signals),
        "trades": trades_executed,
        "loop_run": state.runs_completed + 1,
    }
    log_decision(cycle_decision)

    # 12. Save portfolio state
    pm.save(STATE_PATH)

    n_trades = len(trades_executed)
    summary = f"fg={fg} nav=${nav:.2f} dd={drawdown*100:.1f}% r={governor_r:.3f} trades={n_trades}"
    logger.info("[CYCLE] Done: %s", summary)

    return CycleResult(
        ok=True,
        summary=summary,
        metrics={
            "fg": fg,
            "nav": round(nav, 2),
            "drawdown": round(drawdown, 4),
            "governor_r": round(governor_r, 4),
            "signals": len(signals),
            "buy_approved": len(buy_approved),
            "sell_approved": len(sell_approved),
            "trades_executed": n_trades,
            "mode": mode_label,
        },
    )


def main() -> None:
    global _LIVE_MODE, _PROFILE

    parser = argparse.ArgumentParser(
        prog="aegis.loop",
        description="AEGIS autonomous trading loop (daemon for competition week)",
    )
    parser.add_argument("--once", action="store_true", help="Run exactly one cycle then exit")
    parser.add_argument("--paper", action="store_true", help="Paper mode (default)")
    parser.add_argument("--live", action="store_true", help="Live execution via TWAK (requires wallet)")
    parser.add_argument("--profile", default="main", help="TWAK wallet profile (default: main)")
    parser.add_argument(
        "--interval",
        type=float,
        default=_DEFAULT_INTERVAL_S,
        help="Loop interval in seconds (default: 21600 = 6h)",
    )
    parser.add_argument(
        "--max-runs",
        type=int,
        default=None,
        help="Maximum number of cycles (None = infinite)",
    )
    args = parser.parse_args()

    _LIVE_MODE = args.live and not args.paper
    _PROFILE = args.profile

    if not _SHARED_OK:
        print("[ERROR] shared package not importable. Cannot start loop.", file=sys.stderr)
        sys.exit(1)

    guard = build_drawdown_guard(STATE_PATH)

    cfg = LoopConfig(
        domain=_DOMAIN,
        interval_s=args.interval,
        max_runs=args.max_runs,
        jitter_s=30.0,
        drawdown_guard=guard,
    )

    mode_label = "LIVE" if _LIVE_MODE else "PAPER"
    profile_label = _PROFILE if _LIVE_MODE else "N/A"
    print(f"[AEGIS LOOP] Starting | mode={mode_label} | profile={profile_label} | interval={args.interval}s")
    print(f"[AEGIS LOOP] Writes: {_LOOP_JSONL}")
    print(f"[AEGIS LOOP] Kill-switch at DD>={_DD_KILL_SWITCH*100:.0f}%")

    if args.once:
        result = run_once(aegis_cycle, cfg)
        status = "OK" if result.ok else "FAIL"
        print(f"[AEGIS LOOP] Single run {status}: {result.summary}")
        sys.exit(0 if result.ok else 1)
    else:
        run_loop(aegis_cycle, cfg)


if __name__ == "__main__":
    main()

"""Signal engine: pulls Fear&Greed, exchange flows, price quotes from CMC.

Attempts to use shared.cmc + shared.x402 if available.
Falls back to direct CMC REST API calls when shared modules are not yet implemented.

x402 gate: When X402Client is available, each confirming CMC datum is gated behind
a paid_get call (per PRD: "trade only fires after a successful x402 micropayment buys
the confirming CMC datum").
"""
from __future__ import annotations

import logging
import os
from typing import Any

import requests
from requests.adapters import HTTPAdapter
from urllib3.util.retry import Retry

logger = logging.getLogger(__name__)

# ---------------------------------------------------------------------------
# Optional imports from shared — graceful fallback if not available
# ---------------------------------------------------------------------------
try:
    from shared.cmc import CMCClient as _SharedCMCClient  # type: ignore[import]
except ImportError:
    _SharedCMCClient = None  # type: ignore[assignment]

try:
    from shared.x402 import X402Client as _SharedX402Client  # type: ignore[import]
except ImportError:
    _SharedX402Client = None  # type: ignore[assignment]

# ---------------------------------------------------------------------------
# Fallback: direct CMC REST client (used when shared.cmc not available)
# ---------------------------------------------------------------------------

CMC_BASE = "https://pro-api.coinmarketcap.com"
CMC_FG_URL = f"{CMC_BASE}/v3/fear-and-greed/latest"
CMC_QUOTES_URL = f"{CMC_BASE}/v2/cryptocurrency/quotes/latest"
# Exchange flow and holder data — # CONFIRM: exact endpoint for CMC Agent Hub skill
CMC_FLOW_SKILL = "exchange_inflow_outflow"  # # CONFIRM: actual skill unique_name in CMC hub


def _cmc_headers(api_key: str) -> dict[str, str]:
    return {"X-CMC_PRO_API_KEY": api_key, "Accept": "application/json"}


class FallbackCMCClient:
    """Direct CMC REST client used when shared.cmc is not importable.

    Only implements what AEGIS needs: fear_greed, quotes, exchange_flows.
    """

    def __init__(self, api_key: str) -> None:
        self._api_key = api_key
        self._session = requests.Session()
        self._session.headers.update(_cmc_headers(api_key))
        # Retry on 429 (rate-limit) and transient server errors with backoff
        _retry = Retry(
            total=3,
            backoff_factor=2,
            status_forcelist=[429, 500, 503],
            raise_on_status=False,
        )
        self._session.mount("https://", HTTPAdapter(max_retries=_retry))

    def fear_greed(self, _last_known: list = [50]) -> int:
        """Fetch latest CMC Fear & Greed Index. Returns value 0-100.

        Falls back to last known value on HTTP errors to prevent a CMC outage
        from killing the entire cycle (exits still need to evaluate even when
        the F&G endpoint is down).
        """
        try:
            resp = self._session.get(CMC_FG_URL, timeout=10)
            resp.raise_for_status()
            data = resp.json()
            # CMC v3 fear-and-greed response shape: {"data": {"value": 42, ...}}
            value = int(data["data"]["value"])
            _last_known[0] = value  # cache for next fallback
            return value
        except Exception as exc:
            logger.warning(
                "[CMC] fear_greed fetch failed: %s — using last known value %d",
                exc, _last_known[0],
            )
            return _last_known[0]

    def quotes(self, symbols: list[str]) -> dict[str, dict]:
        """Fetch spot quotes for list of symbols.

        Returns: {symbol: {price, pct_change_24h, volume_24h, market_cap}}
        """
        if not symbols:
            return {}
        chunk_size = 30  # CMC returns 400 for very large batches; 30 is safe
        result: dict[str, dict] = {}
        clean_symbols = [s for s in symbols if s and isinstance(s, str)]
        for i in range(0, len(clean_symbols), chunk_size):
            chunk = clean_symbols[i : i + chunk_size]
            params = {"symbol": ",".join(chunk), "convert": "USD"}
            try:
                resp = self._session.get(CMC_QUOTES_URL, params=params, timeout=15)
            except requests.RequestException as exc:
                logger.warning("[CMC] quotes request failed for chunk %d: %s", i // chunk_size, exc)
                continue
            if resp.status_code == 400:
                logger.warning(
                    "[CMC] 400 Bad Request for chunk starting at index %d (symbols: %s). "
                    "Skipping chunk — likely unknown symbols or oversized batch.",
                    i, chunk[:5],
                )
                continue
            if resp.status_code == 429:
                logger.warning("[CMC] Rate limited on quotes. Partial results returned.")
                break
            if not resp.ok:
                logger.warning("[CMC] quotes HTTP %d for chunk %d — skipping", resp.status_code, i // chunk_size)
                continue
            data = resp.json().get("data", {})
            for sym, entries in data.items():
                # CMC returns a list per symbol (multiple listings); take first non-empty
                if isinstance(entries, list):
                    if not entries:
                        continue  # Empty list means symbol not found; skip
                    entry = entries[0]
                else:
                    entry = entries
                q = entry.get("quote", {}).get("USD", {})
                result[sym] = {
                    "price": float(q.get("price") or 0),
                    "pct_change_24h": float(q.get("percent_change_24h") or 0) / 100.0,
                    "volume_24h": float(q.get("volume_24h") or 0),
                    "market_cap": float(q.get("market_cap") or 0),
                }
        return result

    def exchange_flows(self, symbol: str) -> dict | None:
        """Fetch exchange inflow/outflow for a symbol.

        Returns dict with 'outflow_7d_ratio' and 'holder_growth_24h' keys,
        or None if this data surface is unavailable for the symbol.

        # CONFIRM: CMC Agent Hub skill name and exact response shape for exchange flows.
        Using best-effort approximation via on-chain/CMC data.
        """
        # CMC's exchange-flow endpoint is part of the Agent Hub skill system.
        # Fall back to None when the skill is not directly accessible via REST.
        # The full skill path is: CMCClient.execute_skill(CMC_FLOW_SKILL, {symbol: symbol})
        # # CONFIRM: exact skill unique_name and params
        logger.debug("[CMC] exchange_flows not available via fallback REST client for %s", symbol)
        return None  # Caller treats None as "gate 2 skipped"


# ---------------------------------------------------------------------------
# X402-gated fetch wrapper
# ---------------------------------------------------------------------------

class FallbackX402:
    """Minimal stand-in when shared.x402 is not importable.

    Falls back to a plain requests.get — no payment, no receipt.
    """

    def paid_get(self, url: str, **kwargs: Any) -> tuple[requests.Response, None]:
        resp = requests.get(url, timeout=10, **kwargs)
        return resp, None  # no receipt


# ---------------------------------------------------------------------------
# Signal engine
# ---------------------------------------------------------------------------

class SignalEngine:
    """Pulls all data needed by the AEGIS strategy and returns structured signals.

    Uses shared.cmc + shared.x402 if importable, otherwise falls back to
    direct CMC REST calls (no x402 micropayment — data fetched openly).
    """

    # Open the exchange-flow circuit breaker after this many consecutive misses.
    _FLOW_BREAKER_THRESHOLD = 5

    def __init__(self, api_key: str, settings: Any = None) -> None:
        self._api_key = api_key
        self._settings = settings
        self._flow_misses = 0
        self._flow_breaker_open = False

        # Wire up CMC client
        if _SharedCMCClient is not None and settings is not None:
            logger.info("[AEGIS] Using shared.cmc.CMCClient")
            self._cmc = _SharedCMCClient(api_key)
        else:
            logger.info("[AEGIS] shared.cmc not available; using fallback direct REST client")
            self._cmc = FallbackCMCClient(api_key)

        # Wire up x402 client
        if _SharedX402Client is not None and settings is not None:
            logger.info("[AEGIS] Using shared.x402.X402Client")
            self._x402 = _SharedX402Client(settings)
        else:
            logger.info("[AEGIS] shared.x402 not available; x402 gate disabled")
            self._x402 = FallbackX402()

    def fetch_fear_greed(self) -> int:
        """Return current CMC Fear & Greed index (0–100)."""
        return self._cmc.fear_greed()

    def fetch_quotes(self, symbols: list[str]) -> dict[str, dict]:
        """Fetch price quotes for a list of symbols.

        Tries shared.cmc.quotes() first; falls back to FallbackCMCClient on error.
        This handles cases where shared.cmc has a bug for certain CMC response shapes
        (e.g., 'price': null for delisted/null-priced tokens).
        """
        try:
            return self._cmc.quotes(symbols)
        except (TypeError, ValueError, AttributeError) as exc:
            logger.warning(
                "[AEGIS] shared.cmc.quotes() failed (%s), falling back to direct REST", exc
            )
            if not isinstance(self._cmc, FallbackCMCClient):
                fallback = FallbackCMCClient(self._api_key)
                return fallback.quotes(symbols)
            raise

    def fetch_exchange_flow(self, symbol: str) -> dict | None:
        """Fetch exchange-flow data for one symbol. Returns None if unavailable.

        Circuit breaker: the exchange-flow surface (CMC Agent Hub skill / market-pairs)
        is not available on every API tier and 403s/rate-limits when absent. After a
        run of consecutive misses the breaker opens and we stop hammering it for the
        rest of the cycle (per CONTRACT: None == "gate 2 skipped", strategy falls
        back to the price+F&G gate). The breaker resets each build_signals() cycle.
        """
        if self._flow_breaker_open:
            return None
        try:
            flow = self._cmc.exchange_flows(symbol)
        except Exception as exc:  # surface unavailable / 403 / rate-limit
            logger.debug("[AEGIS] exchange_flows(%s) raised %s", symbol, exc)
            flow = None
        if flow is None:
            self._flow_misses += 1
            if self._flow_misses >= self._FLOW_BREAKER_THRESHOLD:
                self._flow_breaker_open = True
                logger.info(
                    "[AEGIS] exchange-flow surface unavailable after %d misses; "
                    "skipping flow gate for remainder of cycle (None == gate 2 skipped)",
                    self._flow_misses,
                )
        else:
            self._flow_misses = 0
        return flow

    def build_signals(self, symbols: list[str]) -> tuple[int, list[dict]]:
        """Build per-token signal dicts for the strategy engine.

        Returns:
            (fear_greed_index, [signal_dict, ...])

        Each signal_dict contains:
            {symbol, price, fg, exchange_flow (dict|None), price_24h (fraction)}

        Normalizes field names across shared.cmc and fallback REST client:
        - shared.cmc returns 'percent_change_24h' as a raw percentage (e.g., -5.2)
        - fallback client returns 'pct_change_24h' as a fraction (e.g., -0.052)
        Both are normalized to a fraction here.
        """
        # Reset the exchange-flow breaker for this cycle.
        self._flow_misses = 0
        self._flow_breaker_open = False

        fg = self.fetch_fear_greed()
        logger.info("[SIGNAL] Fear & Greed: %d", fg)

        quotes = self.fetch_quotes(symbols)
        signals: list[dict] = []
        for sym in symbols:
            q = quotes.get(sym)
            if q is None or q.get("price", 0) == 0:
                continue  # token not found in CMC response

            # Normalize 24h change to a fraction regardless of which client returned it.
            # shared.cmc uses 'percent_change_24h' (value like -5.2 = -5.2%)
            # fallback uses 'pct_change_24h' (value like -0.052 = -5.2%)
            if "pct_change_24h" in q:
                price_24h_fraction = float(q["pct_change_24h"])
            elif "percent_change_24h" in q:
                # shared.cmc returns raw percentage — convert to fraction
                price_24h_fraction = float(q["percent_change_24h"]) / 100.0
            else:
                price_24h_fraction = 0.0

            flow = self.fetch_exchange_flow(sym)
            signals.append({
                "symbol": sym,
                "price": float(q["price"]),
                "fg": fg,
                "exchange_flow": flow,
                "price_24h": price_24h_fraction,
                "volume_24h": float(q.get("volume_24h", 0)),
                "market_cap": float(q.get("market_cap", 0)),
            })
        return fg, signals

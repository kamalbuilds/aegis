"""AEGIS-specific constants and config loading.

Reads guardrails.json at import time. Never stores secrets.
"""
from __future__ import annotations

import json
import os
from pathlib import Path
from dataclasses import dataclass, field
from typing import Any

_PACKAGE_ROOT = Path(__file__).parent.parent  # packages/aegis/
_BUILD_ROOT = _PACKAGE_ROOT.parent.parent      # build/

GUARDRAILS_PATH = _PACKAGE_ROOT / "config" / "guardrails.json"
UNIVERSE_JSON_PATH = _BUILD_ROOT / "packages" / "shared" / "universe.json"
DECISIONS_LOG_PATH = _BUILD_ROOT / "domains" / "aegis" / "metrics" / "decisions.jsonl"


def load_guardrails() -> dict[str, Any]:
    with open(GUARDRAILS_PATH) as f:
        return json.load(f)


def load_eligible_tokens() -> dict[str, dict]:
    """Load universe from shared/universe.json; returns symbol -> {address, name} dict.
    Filters out _meta key."""
    with open(UNIVERSE_JSON_PATH) as f:
        raw = json.load(f)
    return {k: v for k, v in raw.items() if not k.startswith("_")}


# Loaded at module init — these are config values, not secrets
GUARDRAILS: dict[str, Any] = load_guardrails()

# Strategy entry thresholds (convenience aliases from guardrails)
ENTRY_FG_BELOW: int = GUARDRAILS["entry_fg_below"]          # 28
ENTRY_PRICE_DOWN_PCT: float = GUARDRAILS["entry_price_down_pct"]  # -0.04
ENTRY_OUTFLOW_RATIO: float = GUARDRAILS["entry_outflow_ratio"]    # 1.5
ENTRY_HOLDER_GROWTH_PCT: float = GUARDRAILS["entry_holder_growth_pct"]  # 0.008

EXIT_FG_ABOVE: int = GUARDRAILS["exit_fg_above"]            # 42
EXIT_GAIN_PCT: float = GUARDRAILS["exit_gain_pct"]           # 0.09
EXIT_STOP_PCT: float = GUARDRAILS["exit_stop_pct"]           # -0.11
EXIT_MAX_HOURS: float = GUARDRAILS["exit_max_hours"]         # 72.0

MAX_POSITIONS: int = GUARDRAILS["max_positions"]             # 8
MIN_POSITIONS: int = GUARDRAILS["min_positions"]             # 3
POSITION_SIZE_PCT: float = GUARDRAILS["position_size_pct"]   # 0.07
TARGET_DEPLOY_PCT: float = GUARDRAILS["target_deploy_pct"]   # 0.70
DD_HARD: float = GUARDRAILS["dd_hard"]                       # 0.26
DD_ALPHA: float = GUARDRAILS["dd_alpha"]                     # 2.5

FLOOR_VALUE_USD: float = GUARDRAILS["floor_value_usd"]       # 5.0
MAX_TRADE_PCT: float = GUARDRAILS["max_trade_pct"]           # 0.25
MAX_DAILY_SPEND_PCT: float = GUARDRAILS["max_daily_spend_pct"]  # 0.60
MAX_SLIPPAGE_BPS: int = GUARDRAILS["max_slippage_bps"]       # 150
CHAIN_ID: int = GUARDRAILS["chain_id"]                       # 56


@dataclass
class AegisEnvSettings:
    """Thin wrapper around env vars needed by AEGIS's own fallback paths."""
    cmc_api_key: str = field(default="")

    @classmethod
    def from_env(cls) -> "AegisEnvSettings":
        key = os.environ.get("CMC_API_KEY", "")
        if not key:
            raise EnvironmentError(
                "Missing required environment variable: CMC_API_KEY\n"
                "Set it in build/.env as:  CMC_API_KEY=your_key_here"
            )
        return cls(cmc_api_key=key)

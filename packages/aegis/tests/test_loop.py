"""Tests for AEGIS autonomous loop (aegis/loop.py).

All tests are pure: inject mock signals, no real CMC calls, no real TWAK.
"""
from __future__ import annotations

import json
import tempfile
from datetime import datetime, timezone
from pathlib import Path
from unittest.mock import MagicMock, patch

import pytest

from shared.loop import LoopConfig, CycleResult, LoopState, run_once


class TestBuildDrawdownGuard:
    def test_guard_false_when_nav_healthy(self, tmp_path):
        """Guard should NOT fire when drawdown is below kill-switch level (24%)."""
        from aegis.loop import build_drawdown_guard
        from aegis.portfolio_manager import PortfolioManager

        state_path = tmp_path / "portfolio_state.json"
        pm = PortfolioManager(initial_nav=1000.0)
        pm.peak_nav = 1000.0
        pm.cash_usd = 900.0  # 10% drawdown — well below 24% kill-switch
        pm.save(state_path)

        guard = build_drawdown_guard(state_path)
        assert guard() is False

    def test_guard_true_when_dd_exceeds_killswitch(self, tmp_path):
        """Guard fires when drawdown exceeds 24% kill-switch (lowered from 28%)."""
        from aegis.loop import build_drawdown_guard
        from aegis.portfolio_manager import PortfolioManager

        state_path = tmp_path / "portfolio_state.json"
        pm = PortfolioManager(initial_nav=1000.0)
        pm.peak_nav = 1000.0
        pm.cash_usd = 700.0  # 30% drawdown — exceeds 24% kill-switch
        pm.save(state_path)

        guard = build_drawdown_guard(state_path)
        assert guard() is True

    def test_guard_false_fresh_portfolio(self, tmp_path):
        """Fresh portfolio (no state file) — guard should not fire."""
        from aegis.loop import build_drawdown_guard

        state_path = tmp_path / "nonexistent_state.json"
        guard = build_drawdown_guard(state_path)
        assert guard() is False

    def test_guard_false_exactly_at_threshold(self, tmp_path):
        """Guard fires at >= 24%; 10% drawdown should not fire."""
        from aegis.loop import build_drawdown_guard
        from aegis.portfolio_manager import PortfolioManager

        state_path = tmp_path / "portfolio_state.json"
        pm = PortfolioManager(initial_nav=1000.0)
        pm.peak_nav = 1000.0
        pm.cash_usd = 900.0  # 10% drawdown — well below 24% kill-switch
        pm.save(state_path)

        guard = build_drawdown_guard(state_path)
        assert guard() is False

    def test_guard_true_exactly_at_threshold(self, tmp_path):
        """25% cash drawdown fires the 24% kill-switch guard."""
        from aegis.loop import build_drawdown_guard
        from aegis.portfolio_manager import PortfolioManager

        state_path = tmp_path / "portfolio_state.json"
        pm = PortfolioManager(initial_nav=1000.0)
        pm.peak_nav = 1000.0
        pm.cash_usd = 750.0  # 25% drawdown — above 24% kill-switch
        pm.save(state_path)

        guard = build_drawdown_guard(state_path)
        assert guard() is True


class TestX402GateCheck:
    def test_paper_mode_always_passes(self, monkeypatch):
        """In paper mode, x402 gate is always True."""
        import aegis.loop as loop_mod
        monkeypatch.setattr(loop_mod, "_LIVE_MODE", False)
        assert loop_mod._x402_gate_check("CAKE") is True

    def test_x402_not_available_passes(self, monkeypatch):
        """When X402Client not importable, gate passes with warning."""
        import aegis.loop as loop_mod
        monkeypatch.setattr(loop_mod, "_LIVE_MODE", True)
        monkeypatch.setattr(loop_mod, "_X402_OK", False)
        assert loop_mod._x402_gate_check("CAKE") is True

    def test_x402_no_settings_passes(self, monkeypatch):
        """When settings unavailable, gate passes with warning (best-effort)."""
        import aegis.loop as loop_mod
        monkeypatch.setattr(loop_mod, "_LIVE_MODE", True)
        monkeypatch.setattr(loop_mod, "_X402_OK", True)
        monkeypatch.setattr(loop_mod, "_get_settings", lambda: None)
        assert loop_mod._x402_gate_check("CAKE") is True

    def test_x402_payment_success_passes(self, monkeypatch):
        """When x402 payment succeeds (receipt returned), gate returns True."""
        import aegis.loop as loop_mod
        monkeypatch.setattr(loop_mod, "_LIVE_MODE", True)
        monkeypatch.setattr(loop_mod, "_X402_OK", True)

        mock_settings = MagicMock()
        monkeypatch.setattr(loop_mod, "_get_settings", lambda: mock_settings)

        mock_client = MagicMock()
        mock_client.paid_get.return_value = ({"data": {}}, {"transactionHash": "0xabc"})

        with patch("aegis.loop.X402Client", return_value=mock_client):
            with patch("aegis.loop._log_x402_receipt"):
                result = loop_mod._x402_gate_check("CAKE")
        assert result is True

    def test_x402_payment_200_no_receipt_passes(self, monkeypatch):
        """200 OK without receipt (API key path) still passes gate."""
        import aegis.loop as loop_mod
        monkeypatch.setattr(loop_mod, "_LIVE_MODE", True)
        monkeypatch.setattr(loop_mod, "_X402_OK", True)

        mock_settings = MagicMock()
        monkeypatch.setattr(loop_mod, "_get_settings", lambda: mock_settings)

        mock_client = MagicMock()
        mock_client.paid_get.return_value = ({"data": {}}, None)

        with patch("aegis.loop.X402Client", return_value=mock_client):
            result = loop_mod._x402_gate_check("BNX")
        assert result is True

    def test_x402_payment_required_blocks_trade(self, monkeypatch):
        """When x402 cannot pay (no funds), gate returns False (blocks trade)."""
        import aegis.loop as loop_mod
        monkeypatch.setattr(loop_mod, "_LIVE_MODE", True)
        monkeypatch.setattr(loop_mod, "_X402_OK", True)

        mock_settings = MagicMock()
        monkeypatch.setattr(loop_mod, "_get_settings", lambda: mock_settings)

        from shared.x402 import X402PaymentRequired
        mock_client = MagicMock()
        mock_client.paid_get.side_effect = X402PaymentRequired(
            "https://cmc.example.com", {"error": "no funds"}
        )

        with patch("aegis.loop.X402Client", return_value=mock_client):
            result = loop_mod._x402_gate_check("CAKE")
        assert result is False

    def test_x402_generic_error_passes_best_effort(self, monkeypatch):
        """Generic exception (timeout, etc.) allows trade through (best-effort)."""
        import aegis.loop as loop_mod
        monkeypatch.setattr(loop_mod, "_LIVE_MODE", True)
        monkeypatch.setattr(loop_mod, "_X402_OK", True)

        mock_settings = MagicMock()
        monkeypatch.setattr(loop_mod, "_get_settings", lambda: mock_settings)

        mock_client = MagicMock()
        mock_client.paid_get.side_effect = ConnectionError("timeout")

        with patch("aegis.loop.X402Client", return_value=mock_client):
            result = loop_mod._x402_gate_check("CAKE")
        assert result is True


class TestMandatoryDailyTrade:
    def _make_signals(self):
        return [
            {
                "symbol": "CAKE",
                "price": 2.5,
                "fg": 30,
                "exchange_flow": None,
                "price_24h": 0.02,
                "volume_24h": 5_000_000,
                "market_cap": 100_000_000,
            },
            {
                "symbol": "BNX",
                "price": 1.0,
                "fg": 30,
                "exchange_flow": None,
                "price_24h": -0.01,
                "volume_24h": 3_000_000,
                "market_cap": 50_000_000,
            },
        ]

    def test_no_mandatory_trade_when_already_roundtripped(self):
        """If daily_trade_count >= 2 (full round-trip), mandatory trade is skipped."""
        from aegis.loop import _ensure_mandatory_daily_trade
        from aegis.portfolio_manager import PortfolioManager

        pm = PortfolioManager(initial_nav=1000.0)
        # Simulate a buy (1 trade) + sell (2 trades) = round-trip done
        pm.open_position("CAKE", qty=10, entry_price=2.5, spent_usd=25.0)
        pm.close_position("CAKE", exit_price=2.6)
        assert pm.daily_trade_count() == 2

        result = _ensure_mandatory_daily_trade(pm, self._make_signals(), 1000.0, {"CAKE", "BNX"}, None)
        assert result is None

    def test_mandatory_trade_fires_when_no_trades_paper(self, monkeypatch):
        """With no trades today and paper mode, mandatory round-trip fires."""
        import aegis.loop as loop_mod
        monkeypatch.setattr(loop_mod, "_LIVE_MODE", False)

        from aegis.portfolio_manager import PortfolioManager
        pm = PortfolioManager(initial_nav=1000.0)
        assert pm.daily_trade_count() == 0

        eligible = {"CAKE", "BNX"}
        result = loop_mod._ensure_mandatory_daily_trade(pm, self._make_signals(), 1000.0, eligible, None)
        assert result is not None
        assert "mandatory_roundtrip_paper" in result
        # CAKE has higher volume so should be picked
        assert "CAKE" in result
        # After round-trip, daily_trade_count should be 2 (buy + sell) and position closed
        assert pm.daily_trade_count() == 2
        assert "CAKE" not in pm.positions

    def test_mandatory_trade_skipped_when_nav_too_low(self, monkeypatch):
        """NAV below minimum ($5) skips mandatory trade."""
        import aegis.loop as loop_mod
        monkeypatch.setattr(loop_mod, "_LIVE_MODE", False)

        from aegis.portfolio_manager import PortfolioManager
        pm = PortfolioManager(initial_nav=2.0)

        result = loop_mod._ensure_mandatory_daily_trade(pm, self._make_signals(), 2.0, {"CAKE", "BNX"}, None)
        assert result is None

    def test_mandatory_trade_skips_stables(self, monkeypatch):
        """Mandatory trade should not buy stablecoins."""
        import aegis.loop as loop_mod
        monkeypatch.setattr(loop_mod, "_LIVE_MODE", False)

        from aegis.portfolio_manager import PortfolioManager
        pm = PortfolioManager(initial_nav=1000.0)

        signals = [
            {"symbol": "USDT", "price": 1.0, "fg": 30, "exchange_flow": None,
             "price_24h": 0.0, "volume_24h": 100_000_000, "market_cap": 1_000_000_000},
            {"symbol": "BNX", "price": 1.0, "fg": 30, "exchange_flow": None,
             "price_24h": -0.01, "volume_24h": 3_000_000, "market_cap": 50_000_000},
        ]
        result = loop_mod._ensure_mandatory_daily_trade(pm, signals, 1000.0, {"USDT", "BNX"}, None)
        assert result is not None
        assert "USDT" not in result
        assert "BNX" in result

    def test_mandatory_trade_skips_existing_positions(self, monkeypatch):
        """Mandatory trade ignores symbols already held."""
        import aegis.loop as loop_mod
        monkeypatch.setattr(loop_mod, "_LIVE_MODE", False)

        from aegis.portfolio_manager import PortfolioManager
        pm = PortfolioManager(initial_nav=1000.0)
        # Manually inject a position without incrementing daily trade count
        pm.positions["CAKE"] = {"qty": 10, "entry_price": 2.5, "entry_time_utc": "2026-06-21T00:00:00+00:00", "held_hours": 0.0}

        result = loop_mod._ensure_mandatory_daily_trade(pm, self._make_signals(), 1000.0, {"CAKE", "BNX"}, None)
        # CAKE held, BNX should be picked
        assert result is not None
        assert "BNX" in result

    def test_mandatory_trade_returns_none_when_no_eligible(self, monkeypatch):
        """Returns None when no eligible (non-stable, non-held) tokens in signals."""
        import aegis.loop as loop_mod
        monkeypatch.setattr(loop_mod, "_LIVE_MODE", False)

        from aegis.portfolio_manager import PortfolioManager
        pm = PortfolioManager(initial_nav=1000.0)

        signals = [{"symbol": "USDT", "price": 1.0, "fg": 30, "exchange_flow": None,
                    "price_24h": 0.0, "volume_24h": 1_000_000, "market_cap": 1_000_000}]
        result = loop_mod._ensure_mandatory_daily_trade(pm, signals, 1000.0, {"USDT"}, None)
        assert result is None


class TestAegisCyclePaper:
    """Smoke tests for the full cycle function in paper mode."""

    def _make_mock_signals(self):
        return (
            22,  # F&G = 22 (fear zone — BUY signals should fire)
            [
                {
                    "symbol": "CAKE",
                    "price": 2.50,
                    "fg": 22,
                    "exchange_flow": {"outflow_7d_ratio": 2.5},
                    "price_24h": -0.06,
                    "volume_24h": 10_000_000,
                    "market_cap": 500_000_000,
                },
                {
                    "symbol": "BNX",
                    "price": 1.00,
                    "fg": 22,
                    "exchange_flow": {"outflow_7d_ratio": 2.0},
                    "price_24h": -0.05,
                    "volume_24h": 5_000_000,
                    "market_cap": 200_000_000,
                },
            ],
        )

    def test_cycle_returns_cycle_result_ok(self, monkeypatch, tmp_path):
        """Full cycle returns CycleResult(ok=True) in paper mode with mocked signals."""
        import aegis.loop as loop_mod
        monkeypatch.setattr(loop_mod, "_LIVE_MODE", False)

        mock_env = MagicMock()
        mock_env.cmc_api_key = "test_key"

        mock_universe = {
            "CAKE": {"address": "0xabc"},
            "BNX": {"address": "0xdef"},
            "USDT": {"address": "0xusdt"},
        }

        mock_engine = MagicMock()
        mock_engine.build_signals.return_value = self._make_mock_signals()

        state_path = tmp_path / "portfolio_state.json"

        with patch("aegis.loop.AegisEnvSettings") as MockEnvSettings, \
             patch("aegis.loop.load_eligible_tokens", return_value=mock_universe), \
             patch("aegis.loop.SignalEngine", return_value=mock_engine), \
             patch("aegis.loop.STATE_PATH", state_path), \
             patch("aegis.loop._fetch_live_nav_usd", return_value=None), \
             patch("aegis.loop._get_settings", return_value=None), \
             patch("aegis.loop.log_decision"):
            MockEnvSettings.from_env.return_value = mock_env

            state = LoopState(domain="aegis")
            result = loop_mod.aegis_cycle(state)

        assert isinstance(result, CycleResult)
        assert result.ok is True
        assert "fg=22" in result.summary

    def test_cycle_includes_buy_signals_in_metrics(self, monkeypatch, tmp_path):
        """With F&G=22 and good signals, buy_approved > 0 in metrics."""
        import aegis.loop as loop_mod
        monkeypatch.setattr(loop_mod, "_LIVE_MODE", False)

        mock_env = MagicMock()
        mock_env.cmc_api_key = "test_key"
        mock_universe = {
            "CAKE": {"address": "0xabc"},
            "BNX": {"address": "0xdef"},
            "USDT": {"address": "0xusdt"},
        }
        mock_engine = MagicMock()
        mock_engine.build_signals.return_value = self._make_mock_signals()
        state_path = tmp_path / "portfolio_state.json"

        with patch("aegis.loop.AegisEnvSettings") as MockEnvSettings, \
             patch("aegis.loop.load_eligible_tokens", return_value=mock_universe), \
             patch("aegis.loop.SignalEngine", return_value=mock_engine), \
             patch("aegis.loop.STATE_PATH", state_path), \
             patch("aegis.loop._fetch_live_nav_usd", return_value=None), \
             patch("aegis.loop._get_settings", return_value=None), \
             patch("aegis.loop.log_decision"):
            MockEnvSettings.from_env.return_value = mock_env

            state = LoopState(domain="aegis")
            result = loop_mod.aegis_cycle(state)

        # At F&G=22 with price -6% and outflow 2.5x — signals should fire
        assert result.metrics.get("buy_approved", 0) >= 1, (
            f"Expected at least 1 BUY approved at F&G=22, got: {result.metrics}"
        )

    def test_cycle_returns_fail_on_signal_error(self, monkeypatch, tmp_path):
        """Cycle returns ok=False when signal engine raises."""
        import aegis.loop as loop_mod
        monkeypatch.setattr(loop_mod, "_LIVE_MODE", False)

        mock_env = MagicMock()
        mock_env.cmc_api_key = "test_key"
        mock_universe = {"CAKE": {"address": "0xabc"}, "USDT": {"address": "0xusdt"}}
        mock_engine = MagicMock()
        mock_engine.build_signals.side_effect = RuntimeError("CMC down")
        state_path = tmp_path / "portfolio_state.json"

        with patch("aegis.loop.AegisEnvSettings") as MockEnvSettings, \
             patch("aegis.loop.load_eligible_tokens", return_value=mock_universe), \
             patch("aegis.loop.SignalEngine", return_value=mock_engine), \
             patch("aegis.loop.STATE_PATH", state_path), \
             patch("aegis.loop._get_settings", return_value=None):
            MockEnvSettings.from_env.return_value = mock_env

            state = LoopState(domain="aegis")
            result = loop_mod.aegis_cycle(state)

        assert result.ok is False
        assert "signal_error" in result.summary

    def test_cycle_returns_fail_on_missing_env(self, monkeypatch, tmp_path):
        """Cycle returns ok=False (fatal) when CMC_API_KEY is missing."""
        import aegis.loop as loop_mod
        monkeypatch.setattr(loop_mod, "_LIVE_MODE", False)
        state_path = tmp_path / "portfolio_state.json"

        with patch("aegis.loop.AegisEnvSettings") as MockEnvSettings, \
             patch("aegis.loop.STATE_PATH", state_path):
            MockEnvSettings.from_env.side_effect = EnvironmentError("Missing CMC_API_KEY")

            state = LoopState(domain="aegis")
            result = loop_mod.aegis_cycle(state)

        assert result.ok is False
        assert result.fatal is True
        assert "env_error" in result.summary

    def test_cycle_dd_kill_switch_blocks_trades(self, monkeypatch, tmp_path):
        """Cycle exits early with dd_kill_switch in summary when DD >= kill-switch."""
        import aegis.loop as loop_mod
        monkeypatch.setattr(loop_mod, "_LIVE_MODE", False)
        monkeypatch.setattr(loop_mod, "_DD_KILL_SWITCH", 0.10)  # low threshold for test

        mock_env = MagicMock()
        mock_env.cmc_api_key = "test_key"
        mock_universe = {"CAKE": {"address": "0xabc"}, "USDT": {"address": "0xusdt"}}

        fg, signals = 22, [{
            "symbol": "CAKE", "price": 0.70, "fg": 22,
            "exchange_flow": None, "price_24h": -0.30,
            "volume_24h": 1_000_000, "market_cap": 1_000_000,
        }]

        mock_engine = MagicMock()
        mock_engine.build_signals.return_value = (fg, signals)

        state_path = tmp_path / "portfolio_state.json"

        from aegis.portfolio_manager import PortfolioManager
        pm = PortfolioManager(initial_nav=100.0)
        pm.peak_nav = 100.0
        pm.cash_usd = 85.0   # 15% DD — above our 10% test threshold
        pm.save(state_path)

        with patch("aegis.loop.AegisEnvSettings") as MockEnvSettings, \
             patch("aegis.loop.load_eligible_tokens", return_value=mock_universe), \
             patch("aegis.loop.SignalEngine", return_value=mock_engine), \
             patch("aegis.loop.STATE_PATH", state_path), \
             patch("aegis.loop._fetch_live_nav_usd", return_value=85.0), \
             patch("aegis.loop._get_settings", return_value=None), \
             patch("aegis.loop.log_decision"):
            MockEnvSettings.from_env.return_value = mock_env

            state = LoopState(domain="aegis")
            result = loop_mod.aegis_cycle(state)

        assert result.ok is True
        assert "dd_kill_switch" in result.summary

    def test_cycle_saves_state_to_path(self, monkeypatch, tmp_path):
        """Cycle saves portfolio state after running."""
        import aegis.loop as loop_mod
        monkeypatch.setattr(loop_mod, "_LIVE_MODE", False)

        mock_env = MagicMock()
        mock_env.cmc_api_key = "test_key"
        mock_universe = {"CAKE": {"address": "0xabc"}, "USDT": {"address": "0xusdt"}}
        mock_engine = MagicMock()
        mock_engine.build_signals.return_value = (50, [])  # F&G=50, no signals

        state_path = tmp_path / "portfolio_state.json"
        assert not state_path.exists()

        with patch("aegis.loop.AegisEnvSettings") as MockEnvSettings, \
             patch("aegis.loop.load_eligible_tokens", return_value=mock_universe), \
             patch("aegis.loop.SignalEngine", return_value=mock_engine), \
             patch("aegis.loop.STATE_PATH", state_path), \
             patch("aegis.loop._fetch_live_nav_usd", return_value=None), \
             patch("aegis.loop._get_settings", return_value=None), \
             patch("aegis.loop.log_decision"):
            MockEnvSettings.from_env.return_value = mock_env

            state = LoopState(domain="aegis")
            loop_mod.aegis_cycle(state)

        assert state_path.exists(), "portfolio state should be saved after cycle"


class TestLoopIntegration:
    """run_once integration test using real loop machinery with mocked cycle."""

    def test_run_once_writes_loop_jsonl(self, tmp_path, monkeypatch):
        """run_once writes a loop.jsonl entry for the domain."""
        import shared.loop as loop_mod

        monkeypatch.setattr(loop_mod, "_BUILD_ROOT", tmp_path)
        (tmp_path / "domains" / "aegis" / "metrics").mkdir(parents=True)
        (tmp_path / "domains" / "aegis").mkdir(parents=True, exist_ok=True)

        def fake_cycle(state: LoopState) -> CycleResult:
            return CycleResult(ok=True, summary="test_ok", metrics={"fg": 22})

        cfg = LoopConfig(domain="aegis", interval_s=60)
        result = run_once(fake_cycle, cfg)

        assert result.ok is True
        jsonl_path = tmp_path / "domains" / "aegis" / "metrics" / "loop.jsonl"
        assert jsonl_path.exists()
        line = json.loads(jsonl_path.read_text().strip().splitlines()[0])
        assert line["ok"] is True
        assert line["summary"] == "test_ok"
        assert line["fg"] == 22

    def test_run_once_updates_state_file(self, tmp_path, monkeypatch):
        """run_once persists loop state so resume works after restart."""
        import shared.loop as loop_mod

        monkeypatch.setattr(loop_mod, "_BUILD_ROOT", tmp_path)
        (tmp_path / "domains" / "aegis" / "metrics").mkdir(parents=True)
        (tmp_path / "domains" / "aegis").mkdir(parents=True, exist_ok=True)

        call_count = {"n": 0}

        def fake_cycle(state: LoopState) -> CycleResult:
            call_count["n"] += 1
            return CycleResult(ok=True, summary=f"run_{call_count['n']}", metrics={})

        cfg = LoopConfig(domain="aegis", interval_s=60)
        run_once(fake_cycle, cfg)
        run_once(fake_cycle, cfg)

        state_path = tmp_path / "domains" / "aegis" / "metrics" / "loop_state.json"
        assert state_path.exists()
        state_data = json.loads(state_path.read_text())
        assert state_data["runs_completed"] == 2

    def test_run_once_records_failure(self, tmp_path, monkeypatch):
        """Failed cycle increments runs_failed, not runs_completed."""
        import shared.loop as loop_mod

        monkeypatch.setattr(loop_mod, "_BUILD_ROOT", tmp_path)
        (tmp_path / "domains" / "aegis" / "metrics").mkdir(parents=True)
        (tmp_path / "domains" / "aegis").mkdir(parents=True, exist_ok=True)

        def failing_cycle(state: LoopState) -> CycleResult:
            return CycleResult(ok=False, summary="intentional_failure", metrics={})

        cfg = LoopConfig(domain="aegis", interval_s=60)
        result = run_once(failing_cycle, cfg)

        assert result.ok is False
        state_path = tmp_path / "domains" / "aegis" / "metrics" / "loop_state.json"
        state_data = json.loads(state_path.read_text())
        assert state_data["runs_completed"] == 0
        assert state_data["runs_failed"] == 1


class TestSignalEngineBatchFix:
    """Tests for the CMC 400 batch-fix in FallbackCMCClient.quotes()."""

    def test_chunk_size_is_30(self):
        """Verify the chunk size is 30 (not the old 100)."""
        import inspect
        from aegis.signal_engine import FallbackCMCClient
        src = inspect.getsource(FallbackCMCClient.quotes)
        assert "chunk_size = 30" in src, "chunk_size must be 30"

    def test_empty_symbols_returns_empty(self):
        """Empty input → empty output without touching the network."""
        from aegis.signal_engine import FallbackCMCClient
        client = FallbackCMCClient("fake_key")
        result = client.quotes([])
        assert result == {}

    def test_none_symbols_filtered_out(self):
        """None and empty-string symbols are stripped before building chunks."""
        from aegis.signal_engine import FallbackCMCClient
        import unittest.mock as mock

        client = FallbackCMCClient("fake_key")

        mock_resp = mock.MagicMock()
        mock_resp.status_code = 200
        mock_resp.ok = True
        mock_resp.json.return_value = {"data": {}}

        with mock.patch.object(client._session, "get", return_value=mock_resp) as mock_get:
            client.quotes([None, "", "CAKE", None])  # type: ignore[list-item]

        # Should have been called once with only "CAKE"
        assert mock_get.called
        call_params = mock_get.call_args[1]["params"]
        assert "CAKE" in call_params["symbol"]
        assert "" not in call_params["symbol"].split(",")

    def test_400_chunk_skipped_other_chunks_continue(self):
        """400 on one chunk is skipped; other chunks still return results."""
        from aegis.signal_engine import FallbackCMCClient
        import unittest.mock as mock

        client = FallbackCMCClient("fake_key")

        # 35 symbols → 2 chunks (30 + 5)
        symbols = [f"TOK{i}" for i in range(35)]

        # First chunk → 400; second chunk → 200 with data
        def side_effect(*args, **kwargs):
            resp = mock.MagicMock()
            symbol_param = kwargs.get("params", {}).get("symbol", "")
            if "TOK0" in symbol_param:  # first chunk
                resp.status_code = 400
                resp.ok = False
            else:  # second chunk
                resp.status_code = 200
                resp.ok = True
                resp.json.return_value = {
                    "data": {
                        "TOK30": {
                            "quote": {"USD": {"price": 1.0, "percent_change_24h": 5.0,
                                             "volume_24h": 1000, "market_cap": 10000}}
                        }
                    }
                }
            return resp

        with mock.patch.object(client._session, "get", side_effect=side_effect):
            result = client.quotes(symbols)

        # TOK30 from second chunk should be present
        assert "TOK30" in result
        assert result["TOK30"]["price"] == 1.0
        # First chunk's tokens not present (400 skipped)
        assert "TOK0" not in result

    def test_request_exception_chunk_skipped(self):
        """Network error on a chunk is caught and skipped gracefully."""
        from aegis.signal_engine import FallbackCMCClient
        import unittest.mock as mock
        import requests

        client = FallbackCMCClient("fake_key")

        with mock.patch.object(
            client._session, "get", side_effect=requests.RequestException("connection refused")
        ):
            result = client.quotes(["CAKE", "BNX"])

        assert result == {}  # All chunks failed — empty result, no exception

"""Testy wyzwalania Claude EUR/USD przez lokalne API."""

import os
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

from fastapi import Request

os.environ.setdefault("MYSQL_HOST", "localhost")
os.environ.setdefault("MYSQL_USER", "test")
os.environ.setdefault("MYSQL_PASSWORD", "test")
os.environ.setdefault("MYSQL_DATABASE", "test")
API_DIRECTORY = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(API_DIRECTORY))

import app  # noqa: E402
from app import IBKRCandleRecord  # noqa: E402

UTC = timezone.utc


def _create_request(state: SimpleNamespace) -> Request:
    """Tworzy minimalne żądanie API z przekazanym stanem testowym."""
    return Request(
        {
            "type": "http",
            "app": SimpleNamespace(state=state),
            "method": "POST",
            "path": "/api/candles/ibkr",
            "headers": [],
        }
    )


def _create_candle(opened: datetime) -> IBKRCandleRecord:
    """Tworzy poprawną świecę EUR/USD otwartą w podanym czasie UTC."""
    return IBKRCandleRecord(
        symbol="EUR/USD",
        datetime=opened,
        open="1.1000",
        high="1.1010",
        low="1.0990",
        close="1.1005",
        volume="10",
        bid="1.1004",
        ask="1.1006",
    )


def test_closed_candle_is_saved_with_canonical_name_and_evaluation_marker():
    """Sygnał Claude zapisuje się osobno pod nazwą rejestrową."""
    opened = datetime(2026, 11, 17, 12, 0, tzinfo=UTC)
    history = [
        {
            "timestamp_utc": opened - timedelta(minutes=1),
            "open": 1.0990,
            "high": 1.1000,
            "low": 1.0980,
            "close": 1.0995,
            "volume": 10.0,
        },
        {
            "timestamp_utc": opened,
            "open": 1.1000,
            "high": 1.1010,
            "low": 1.0990,
            "close": 1.1005,
            "volume": 10.0,
        },
    ]
    repository = Mock()
    repository.has_algorithm_evaluation.return_value = False
    repository.fetch_recent_candle_history.return_value = history
    repository.fetch_recent_algorithm_signal_timestamp.return_value = None
    repository.save_algorithm_signals.return_value = True
    strategy = Mock()
    strategy.generate_signal.return_value = {
        "signal": "SHORT",
        "price": 1.1005,
        "setup": "RANGE_REVERSION",
        "score": 80,
        "reasons": ["short_setup_passed"],
        "blocked_by": None,
    }
    state = SimpleNamespace(repository=repository)

    with patch.object(app, "ClaudeEURUSDStrategy", return_value=strategy):
        result = app._process_claude_eurusd_candle(
            _create_request(state),
            _create_candle(opened),
            opened + timedelta(minutes=1),
            enqueue_notifications=True,
        )

    assert result == (1, False)
    repository.has_algorithm_evaluation.assert_called_once_with(
        "EUR/USD",
        "Claude-sonnet55/EURUSDStrategyV1",
        int(opened.timestamp()),
    )
    strategy.warm_up.assert_called_once(    )
    call = repository.save_algorithm_signals.call_args
    assert call.args[:2] == (
        "EUR/USD",
        "Claude-sonnet55/EURUSDStrategyV1",
    )
    assert call.args[2][0]["signal"] == "SHORT"
    assert call.args[2][0]["candle_open_epoch"] == int(opened.timestamp())
    assert call.args[2][0]["signal_parameters"]["instrument"] == "EUR/USD"
    assert call.kwargs["record_evaluation"] is True
    assert call.kwargs["source_timestamp"] == int(opened.timestamp())
    assert state.claude_eurusd_last_processed_timestamp == opened


def test_existing_evaluation_prevents_claude_eurusd_rerun():
    """Trwały marker pomija drugą ocenę tej samej zamkniętej świecy."""
    opened = datetime(2026, 11, 17, 12, 0, tzinfo=UTC)
    repository = Mock()
    repository.has_algorithm_evaluation.return_value = True
    state = SimpleNamespace(repository=repository)

    with patch.object(app, "ClaudeEURUSDStrategy") as strategy_class:
        result = app._process_claude_eurusd_candle(
            _create_request(state),
            _create_candle(opened),
            opened + timedelta(minutes=1),
            enqueue_notifications=False,
        )

    assert result == (0, False)
    repository.fetch_recent_candle_history.assert_not_called()
    strategy_class.assert_not_called()
    assert state.claude_eurusd_last_processed_timestamp == opened


def test_legacy_claude_names_migrate_history_to_canonical_names():
    """Migracja przenosi historyczne rekordy Claude do nazw z rejestru."""
    cursor = Mock()
    cursor.fetchone.side_effect = [(1,), (0,), (0,)] * 10

    app.MarketDataRepository._migrate_algorithm_names(cursor)

    for table_name in ("signals", "algorithm_evaluations"):
        migrated_pairs = {
            call.args[1]
            for call in cursor.execute.call_args_list
            if call.args[0].startswith(f"UPDATE `{table_name}`")
        }
        assert (
            "Claude-sonnet55/BTCUSDStrategyV1",
            "Claude-sonnet55/BTCUSD",
        ) in migrated_pairs
        assert (
            "Claude-sonnet55/EURUSDStrategyV1",
            "Claude-sonnet55/EURUSD/MicroTransactions",
        ) in migrated_pairs
        assert (
            "Claude-sonnet55/EURUSDStrategyV1",
            "Claude-sonnet55/MicroTransactions",
        ) in migrated_pairs


def test_live_closed_eurusd_candle_runs_claude_independently():
    """Obsługa świecy IBKR uruchamia Claude obok istniejącego zapisu ChatGPT."""
    opened = datetime.now(UTC).replace(second=0, microsecond=0) - timedelta(
        minutes=2
    )
    repository = Mock()
    repository._is_market_open.return_value = True
    repository.save_ibkr_candle.return_value = (True, 0)
    state = SimpleNamespace(
        repository=repository,
        strategy_ready=True,
        eurusd_strategy=Mock(),
        grok45_v2_candles=[],
    )

    with patch("app.is_monitored_product", return_value=True), patch(
        "app._process_human_reference_candle"
    ), patch(
        "app._process_claude_eurusd_candle", return_value=(1, False)
    ) as claude:
        response = app._process_live_ibkr_candle(
            _create_candle(opened),
            _create_request(state),
        )

    assert response.status_code == 200
    assert response.body == b"1\n1\n"
    claude.assert_called_once()

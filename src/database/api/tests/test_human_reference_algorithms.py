"""Testy przepływu sygnałów algorytmów wzorcowych."""

from __future__ import annotations

import os
import sys
import unittest
from datetime import datetime, timezone
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

os.environ.setdefault("MYSQL_HOST", "localhost")
os.environ.setdefault("MYSQL_USER", "test")
os.environ.setdefault("MYSQL_PASSWORD", "test")
os.environ.setdefault("MYSQL_DATABASE", "test")
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import app as market_api  # noqa: E402


class HumanReferenceAlgorithmIntegrationTests(unittest.TestCase):
    """Sprawdza zapis obu kierunków i wykluczenie instrumentów opóźnionych."""

    def test_saves_both_signals_without_ai_or_notification(self) -> None:
        opened = datetime(2026, 12, 1, 12, 0, tzinfo=timezone.utc)
        repository = Mock()
        repository._is_market_open.return_value = True
        repository.has_algorithm_evaluation.return_value = False
        repository.fetch_recent_human_candle_history.return_value = [
            {
                "timestamp_utc": opened,
                "open": 1.0,
                "high": 1.2,
                "low": 0.9,
                "close": 1.1,
            }
        ]
        repository.save_algorithm_signals.return_value = True
        request = SimpleNamespace(
            app=SimpleNamespace(state=SimpleNamespace(repository=repository))
        )
        random_strategy = Mock()
        random_strategy.evaluate.return_value = ("LONG", "SHORT")
        simple_strategy = Mock()
        simple_strategy.evaluate.return_value = ()

        with (
            patch.object(market_api, "human_random_strategy", random_strategy),
            patch.object(market_api, "human_simple_strategy", simple_strategy),
        ):
            signal_count = market_api._process_human_reference_candle(
                request,
                "EUR/USD",
                opened,
                datetime(2026, 12, 1, 12, 1, tzinfo=timezone.utc),
                source="ibkr",
            )

        self.assertEqual(signal_count, 2)
        self.assertEqual(repository.save_algorithm_signals.call_count, 2)
        random_save = repository.save_algorithm_signals.call_args_list[0]
        self.assertEqual(
            [signal["signal"] for signal in random_save.args[2]],
            ["LONG", "SHORT"],
        )
        self.assertFalse(random_save.kwargs["save_signal_potential"])
        self.assertFalse(random_save.kwargs["enqueue_notification"])

    def test_skips_ger30_and_es(self) -> None:
        repository = Mock()
        request = SimpleNamespace(
            app=SimpleNamespace(state=SimpleNamespace(repository=repository))
        )
        opened = datetime(2026, 12, 1, 12, 0, tzinfo=timezone.utc)

        for symbol in ("GER30", "ES"):
            with self.subTest(symbol=symbol):
                result = market_api._process_human_reference_candle(
                    request,
                    symbol,
                    opened,
                    datetime(2026, 12, 1, 12, 1, tzinfo=timezone.utc),
                    source="ibkr",
                )
                self.assertEqual(result, 0)

        repository._is_market_open.assert_not_called()
        repository.has_algorithm_evaluation.assert_not_called()

    def test_saves_opposite_signals_in_one_database_transaction(self) -> None:
        opened_epoch = int(
            datetime(2026, 12, 1, 12, 0, tzinfo=timezone.utc).timestamp()
        )
        cursor = Mock()
        connection = Mock()
        connection.cursor.return_value = cursor
        inserted_signal_directions = []

        def execute(query: str, parameters: tuple[object, ...]) -> None:
            if "INSERT IGNORE INTO algorithm_evaluations" in query:
                cursor.rowcount = 1
                cursor.lastrowid = 41
            elif "INSERT IGNORE INTO signals" in query:
                inserted_signal_directions.append(parameters[3])
                cursor.rowcount = 1
                cursor.lastrowid = 42 + len(inserted_signal_directions)

        cursor.execute.side_effect = execute
        repository = object.__new__(market_api.MarketDataRepository)
        repository.database_settings = {}
        signals = [
            {
                "signal": direction,
                "price": 1.1,
                "timestamp": "2026-12-01T12:01:00Z",
                "candle_open_epoch": opened_epoch,
                "signal_parameters": {"reference_algorithm": True},
            }
            for direction in ("LONG", "SHORT")
        ]

        with patch.object(
            market_api.mysql.connector,
            "connect",
            return_value=connection,
        ):
            saved = repository.save_algorithm_signals(
                "EUR/USD",
                market_api.HUMAN_RANDOM_STRATEGY_NAME,
                signals,
                1,
                source_timestamp=opened_epoch,
                save_signal_potential=False,
                enqueue_notification=False,
            )

        self.assertTrue(saved)
        self.assertEqual(inserted_signal_directions, ["long", "short"])
        connection.commit.assert_called_once()
        connection.rollback.assert_not_called()
        connection.close.assert_called_once()


if __name__ == "__main__":
    unittest.main()

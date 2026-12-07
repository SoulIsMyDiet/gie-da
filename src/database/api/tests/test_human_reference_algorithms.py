"""Testy przepływu sygnałów algorytmów wzorcowych."""

from __future__ import annotations

import os
import sys
import unittest
from datetime import datetime, timedelta, timezone
from decimal import Decimal
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import ANY, Mock, call, patch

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
                "timestamp_utc": opened - timedelta(minutes=9 - index),
                "open": 1.0,
                "high": 1.2,
                "low": 0.9,
                "close": 1.1,
            }
            for index in range(10)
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
        repository.fetch_recent_human_candle_history.assert_called_once_with(
            "EUR/USD",
            10,
            opened,
            source="ibkr",
        )
        random_save = repository.save_algorithm_signals.call_args_list[0]
        simple_save = repository.save_algorithm_signals.call_args_list[1]
        self.assertEqual(
            [signal["signal"] for signal in random_save.args[2]],
            ["LONG", "SHORT"],
        )
        self.assertEqual(
            random_save.args[1], market_api.HUMAN_RANDOM_STRATEGY_NAME
        )
        self.assertEqual(
            simple_save.args[1], market_api.HUMAN_SIMPLE_STRATEGY_NAME
        )
        simple_strategy.evaluate.assert_called_once()
        self.assertEqual(len(simple_strategy.evaluate.call_args.args[0]), 10)
        self.assertEqual(random_save.args[3], 6)
        self.assertEqual(simple_save.args[3], 10)
        self.assertTrue(random_save.kwargs["save_signal_potential"])
        self.assertFalse(random_save.kwargs["enqueue_notification"])
        self.assertNotIn(
            market_api.HUMAN_SIMPLE_V1_STRATEGY_NAME,
            [call.args[1] for call in repository.save_algorithm_signals.call_args_list],
        )
        self.assertNotIn(
            call(
                "EUR/USD",
                market_api.HUMAN_SIMPLE_V1_STRATEGY_NAME,
                ANY,
            ),
            repository.has_algorithm_evaluation.call_args_list,
        )

    def test_backfills_human_potential_only_when_source_quotes_exist(self) -> None:
        """Uzupełnia potencjał algorytmów human wyłącznie dla bid/ask."""
        cursor = Mock()
        repository = object.__new__(market_api.MarketDataRepository)
        repository.signal_potential_calculator = SimpleNamespace(
            SPREADS_BY_PRODUCT={"EUR/USD": Decimal("0.00030")}
        )

        repository._sync_signal_potention_spreads(cursor)

        legacy_query, legacy_parameters = cursor.execute.call_args_list[0].args
        human_query, human_parameters = cursor.execute.call_args_list[1].args
        self.assertEqual(
            legacy_parameters[-len(market_api.HUMAN_REFERENCE_STRATEGY_NAMES):],
            market_api.HUMAN_REFERENCE_STRATEGY_NAMES,
        )
        self.assertIn("s.algorithm_name NOT IN", legacy_query)
        self.assertIn("INNER JOIN candles_IBKR AS source_candle", human_query)
        self.assertNotIn(
            market_api.HUMAN_SIMPLE_V1_STRATEGY_NAME,
            human_parameters,
        )
        self.assertIn("source_candle.bid IS NOT NULL", human_query)
        self.assertIn("source_candle.ask IS NOT NULL", human_query)
        self.assertEqual(
            human_parameters, market_api.HUMAN_ACTIVE_REFERENCE_STRATEGY_NAMES
        )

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
        inserted_potential_signal_ids = []

        def execute(query: str, parameters: tuple[object, ...]) -> None:
            if "INSERT IGNORE INTO algorithm_evaluations" in query:
                cursor.rowcount = 1
                cursor.lastrowid = 41
            elif "INSERT IGNORE INTO signals" in query:
                inserted_signal_directions.append(parameters[3])
                cursor.rowcount = 1
                cursor.lastrowid = 42 + len(inserted_signal_directions)
            elif "INSERT INTO signal_potention" in query:
                inserted_potential_signal_ids.append(parameters[0])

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

        with (
            patch.object(
                market_api.mysql.connector,
                "connect",
                return_value=connection,
            ),
            patch.object(
                market_api.MarketDataRepository,
                "_fetch_ibkr_spread_from_cursor",
                return_value=Decimal("0.00030"),
            ),
        ):
            saved = repository.save_algorithm_signals(
                "EUR/USD",
                market_api.HUMAN_SIMPLE_STRATEGY_NAME,
                signals,
                10,
                source_timestamp=opened_epoch,
                save_signal_potential=True,
                enqueue_notification=False,
            )

        self.assertTrue(saved)
        self.assertEqual(inserted_signal_directions, ["long", "short"])
        self.assertEqual(inserted_potential_signal_ids, [43, 44])
        connection.commit.assert_called_once()
        connection.rollback.assert_not_called()
        connection.close.assert_called_once()

    def test_disabled_v1_cannot_write_signals_or_potential(self) -> None:
        repository = object.__new__(market_api.MarketDataRepository)
        repository.database_settings = {}

        with patch.object(market_api.mysql.connector, "connect") as connect:
            with self.assertRaisesRegex(ValueError, "nieaktywny"):
                repository.save_algorithm_signals(
                    "EUR/USD",
                    market_api.HUMAN_SIMPLE_V1_STRATEGY_NAME,
                    [],
                    6,
                    source_timestamp=1,
                    save_signal=True,
                    save_signal_potential=True,
                )

        connect.assert_not_called()

    def test_saves_human_signals_without_potential_when_quotes_are_missing(
        self,
    ) -> None:
        """Zachowuje sygnały, ale pomija potencjał bez spreadu bid-ask."""
        cursor = Mock()
        connection = Mock()
        connection.cursor.return_value = cursor
        executed_queries = []

        def execute(query: str, parameters: tuple[object, ...]) -> None:
            executed_queries.append(query)
            if "INSERT IGNORE INTO algorithm_evaluations" in query:
                cursor.rowcount = 1
                cursor.lastrowid = 41
            elif "INSERT IGNORE INTO signals" in query:
                cursor.rowcount = 1
                cursor.lastrowid = 42

        cursor.execute.side_effect = execute
        repository = object.__new__(market_api.MarketDataRepository)
        repository.database_settings = {}
        opened_epoch = int(
            datetime(2026, 12, 1, 12, 0, tzinfo=timezone.utc).timestamp()
        )
        signal = {
            "signal": "LONG",
            "price": 1.1,
            "timestamp": "2026-12-01T12:01:00Z",
            "candle_open_epoch": opened_epoch,
            "signal_parameters": {"reference_algorithm": True},
        }

        with (
            patch.object(
                market_api.mysql.connector,
                "connect",
                return_value=connection,
            ),
            patch.object(
                market_api.MarketDataRepository,
                "_fetch_ibkr_spread_from_cursor",
                return_value=None,
            ),
        ):
            saved = repository.save_algorithm_signals(
                "EUR/USD",
                market_api.HUMAN_RANDOM_STRATEGY_NAME,
                [signal],
                1,
                source_timestamp=opened_epoch,
                save_signal_potential=True,
                enqueue_notification=False,
            )

        self.assertTrue(saved)
        self.assertFalse(
            any(
                "INSERT INTO signal_potention" in query
                for query in executed_queries
            )
        )
        connection.commit.assert_called_once()


if __name__ == "__main__":
    unittest.main()

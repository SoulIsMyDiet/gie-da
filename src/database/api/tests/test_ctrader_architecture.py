"""Testuje granice integracji cTrader bez połączenia z brokerem ani MySQL."""

from __future__ import annotations

import sys
import unittest
from datetime import datetime, timezone
from decimal import Decimal
from pathlib import Path
from unittest.mock import Mock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from ctrader import (  # noqa: E402
    CTraderCandleRecord,
    CTraderConfig,
    CTraderConfigurationError,
    CTraderMarketDataRepository,
    CTraderTickRecord,
    initialize_schema,
)


class CTraderConfigurationTests(unittest.TestCase):
    """Sprawdza bezpieczne ustawienia i tryb nieaktywnej integracji."""

    def test_empty_environment_leaves_ctrader_unconfigured(self) -> None:
        """Brak danych cTrader nie jest błędem dla pozostałej aplikacji."""
        config = CTraderConfig.from_environment({})

        self.assertFalse(config.is_configured)
        self.assertEqual(
            config.missing_settings,
            (
                "CTRADER_CLIENT_ID",
                "CTRADER_CLIENT_SECRET",
                "CTRADER_ACCESS_TOKEN",
                "CTRADER_REFRESH_TOKEN",
                "CTRADER_ACCOUNT_ID",
                "CTRADER_ENVIRONMENT",
            ),
        )

    def test_secrets_are_not_in_configuration_repr(self) -> None:
        """Reprezentacja konfiguracji nie ujawnia wartości poufnych."""
        config = CTraderConfig.from_environment(
            {
                "CTRADER_CLIENT_ID": "public-id",
                "CTRADER_CLIENT_SECRET": "hidden-secret",
                "CTRADER_ACCESS_TOKEN": "hidden-access",
                "CTRADER_REFRESH_TOKEN": "hidden-refresh",
                "CTRADER_ACCOUNT_ID": "12345",
                "CTRADER_ENVIRONMENT": "DEMO",
            }
        )

        self.assertTrue(config.is_configured)
        self.assertNotIn("hidden-secret", repr(config))
        self.assertNotIn("hidden-access", repr(config))
        self.assertNotIn("hidden-refresh", repr(config))
        self.assertEqual(config.environment, "demo")

    def test_invalid_account_id_is_reported(self) -> None:
        """Niepoprawny identyfikator konta jest odrzucony przed połączeniem."""
        with self.assertRaises(CTraderConfigurationError):
            CTraderConfig.from_environment({"CTRADER_ACCOUNT_ID": "not-an-id"})


class CTraderMarketDataTests(unittest.TestCase):
    """Weryfikuje schemat, walidację i bezpieczny zapis danych rynkowych."""

    def test_schema_adds_only_separate_ctrader_tables(self) -> None:
        """Nowe tabele rozdzielają trendbary od surowych kwotowań."""
        cursor = Mock()

        initialize_schema(cursor)

        statements = [call.args[0] for call in cursor.execute.call_args_list]
        candle_schema = next(
            statement
            for statement in statements
            if "CREATE TABLE IF NOT EXISTS candles_cTrader" in statement
        )
        quote_schema = next(
            statement
            for statement in statements
            if "CREATE TABLE IF NOT EXISTS quotes_cTrader" in statement
        )
        self.assertIn("timeframe VARCHAR(16) NOT NULL", candle_schema)
        self.assertIn("volume DECIMAL(30, 10) NULL", candle_schema)
        self.assertIn("price_basis", candle_schema)
        self.assertIn("datetime, utc_offset_minutes", candle_schema)
        self.assertIn("quote_side ENUM('BID', 'ASK')", quote_schema)
        self.assertIn(
            "quote_source ENUM('LIVE_SPOT', 'HISTORICAL_TICK')", quote_schema
        )
        self.assertIn("price DECIMAL(20, 10) NOT NULL", quote_schema)
        self.assertTrue(all("candles_IBKR" not in sql for sql in statements))

    def test_candle_model_preserves_interval_and_unknown_price_basis(self) -> None:
        """Historyczne OHLC nie jest automatycznie oznaczane jako Bid lub Ask."""
        candle = CTraderCandleRecord(
            ctrader_account_id=12345,
            ctrader_symbol_id=678,
            symbol="EUR/USD",
            timeframe="M1",
            datetime=datetime(2026, 1, 15, 12, 34, tzinfo=timezone.utc),
            open=Decimal("1.10000"),
            high=Decimal("1.10100"),
            low=Decimal("1.09900"),
            close=Decimal("1.10050"),
            volume=Decimal("12"),
        )

        self.assertEqual(candle.price_basis, "UNKNOWN")
        self.assertEqual(candle.timeframe, "M1")
        with self.assertRaises(ValueError):
            CTraderCandleRecord(
                ctrader_account_id=12345,
                ctrader_symbol_id=678,
                symbol="EUR/USD",
                timeframe="M1",
                datetime=datetime(2026, 1, 15, 12, 34),
                open=Decimal("1.1"),
                high=Decimal("1.2"),
                low=Decimal("1.0"),
                close=Decimal("1.15"),
            )

    def test_candle_write_keeps_market_timestamp_and_source_metadata(self) -> None:
        """Zapis utrzymuje interwał, ID cTrader i warszawski offset świecy."""
        repository = CTraderMarketDataRepository(
            {"host": "localhost", "database": "test"}
        )
        candle = CTraderCandleRecord(
            ctrader_account_id=12345,
            ctrader_symbol_id=678,
            symbol="EUR/USD",
            timeframe="M1",
            datetime=datetime(2026, 1, 15, 12, 34, tzinfo=timezone.utc),
            open=Decimal("1.10000"),
            high=Decimal("1.10100"),
            low=Decimal("1.09900"),
            close=Decimal("1.10050"),
            volume=None,
        )
        connection = Mock()
        cursor = Mock()
        connection.cursor.return_value = cursor

        with patch(
            "ctrader.repository.mysql.connector.connect",
            return_value=connection,
        ):
            repository.save_candle(candle)

        insert_sql, insert_values = next(
            call.args
            for call in cursor.execute.call_args_list
            if "INSERT INTO candles_cTrader" in call.args[0]
        )
        self.assertIn("timeframe", insert_sql)
        self.assertEqual(insert_values[:5], (
            12345,
            678,
            "EUR/USD",
            "M1",
            datetime(2026, 1, 15, 13, 34),
        ))
        self.assertEqual(insert_values[10:], ("UNKNOWN", 60))
        self.assertIsNone(insert_values[9])
        connection.commit.assert_called_once()
        connection.close.assert_called_once()

    def test_tick_write_stores_only_the_received_quote_side(self) -> None:
        """Brakujący ASK nie jest sztucznie tworzony z ceny BID."""
        repository = CTraderMarketDataRepository(
            {"host": "localhost", "database": "test"}
        )
        tick = CTraderTickRecord(
            ctrader_account_id=12345,
            ctrader_symbol_id=678,
            symbol="EUR/USD",
            datetime=datetime(2026, 1, 15, 12, 34, 0, 123000, tzinfo=timezone.utc),
            side="BID",
            price=Decimal("1.10040"),
            source="HISTORICAL_TICK",
        )
        connection = Mock()
        cursor = Mock()
        connection.cursor.return_value = cursor

        with patch(
            "ctrader.repository.mysql.connector.connect",
            return_value=connection,
        ):
            repository.save_tick(tick)

        insert_sql, insert_values = next(
            call.args
            for call in cursor.execute.call_args_list
            if "INSERT INTO quotes_cTrader" in call.args[0]
        )
        self.assertIn("quote_side", insert_sql)
        self.assertEqual(insert_values, (
            12345,
            678,
            "EUR/USD",
            datetime(2026, 1, 15, 13, 34, 0, 123000),
            "BID",
            Decimal("1.10040"),
            "HISTORICAL_TICK",
            60,
        ))
        connection.commit.assert_called_once()


if __name__ == "__main__":
    unittest.main()

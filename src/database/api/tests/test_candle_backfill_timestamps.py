"""Sprawdza format czasu luk świecowych zwracanych klientowi C++."""

from __future__ import annotations

import os
import sys
import unittest
from datetime import datetime, timezone, tzinfo
from decimal import Decimal
from pathlib import Path
from unittest.mock import Mock, patch

os.environ.setdefault("MYSQL_HOST", "localhost")
os.environ.setdefault("MYSQL_USER", "test")
os.environ.setdefault("MYSQL_PASSWORD", "test")
os.environ.setdefault("MYSQL_DATABASE", "test")
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import app  # noqa: E402


class CandleBackfillTimestampTests(unittest.TestCase):
    """Weryfikuje 19-znakowy kontrakt czasu używany podczas uzupełniania luk."""

    def test_missing_times_use_cpp_compatible_timestamp_format(self) -> None:
        """Zwrócone czasy nie zawierają dodatkowego tekstu po sekundach."""
        fixed_now = datetime(2026, 11, 17, 12, 0, tzinfo=timezone.utc)

        class FixedDateTime(datetime):
            """Zwraca stały czas, aby test nie zależał od chwili uruchomienia."""

            @classmethod
            def now(cls, tz: tzinfo | None = None) -> datetime:
                """Zwraca ustalony czas w żądanej strefie."""
                return fixed_now.astimezone(tz) if tz is not None else fixed_now

        repository = app.MarketDataRepository()
        connection = Mock()
        cursor = Mock()
        connection.cursor.return_value = cursor
        cursor.fetchall.return_value = [(datetime(2026, 11, 17, 11, 57), 0)]

        with patch.object(app, "datetime", FixedDateTime), \
                patch.object(app.mysql.connector, "connect", return_value=connection), \
                patch.object(repository, "_is_market_open", return_value=True), \
                patch.object(repository, "_upsert_candle_gaps"):
            has_existing_candles, missing_times, total_missing_count = (
                repository.fetch_missing_candle_times("ES", limit=10)
            )

        self.assertTrue(has_existing_candles)
        self.assertEqual(total_missing_count, 2)
        self.assertEqual(
            missing_times,
            ["2026-11-17 11:58:00", "2026-11-17 11:59:00"],
        )
        self.assertTrue(all(len(timestamp) == 19 for timestamp in missing_times))


class IBKRCandlePersistenceTests(unittest.TestCase):
    """Weryfikuje zapis świec IBKR w osobnej tabeli i czasie warszawskim."""

    def test_strategy_history_reads_only_candle_fields(self) -> None:
        """Pobiera OHLCV zgodne z polami używanymi przez strategię."""
        repository = app.MarketDataRepository()
        connection = Mock()
        cursor = Mock()
        connection.cursor.return_value = cursor
        cursor.fetchall.return_value = [
            (
                datetime(2026, 1, 15, 13, 34),
                60,
                Decimal("1.10000"),
                Decimal("1.10100"),
                Decimal("1.09900"),
                Decimal("1.10050"),
                Decimal("10"),
            )
        ]

        with patch(
            "app.mysql.connector.connect", return_value=connection
        ):
            candles = repository.fetch_candle_history("EUR/USD")

        query = cursor.execute.call_args.args[0]
        self.assertIn(
            "SELECT datetime, utc_offset_minutes, open, high, low, close",
            query,
        )
        self.assertIn("volume\n                    FROM candles_IBKR", query)
        self.assertNotIn("bid, ask", query)
        self.assertEqual(len(candles), 1)
        self.assertEqual(
            candles[0].timestamp,
            datetime(2026, 1, 15, 12, 34, tzinfo=timezone.utc),
        )
        self.assertEqual(
            (
                candles[0].open,
                candles[0].high,
                candles[0].low,
                candles[0].close,
                candles[0].volume,
            ),
            (1.1, 1.101, 1.099, 1.1005, 10.0),
        )
        connection.close.assert_called_once()

    def test_spread_uses_the_exact_ibkr_bar_for_the_signal_open_time(self) -> None:
        """Oblicza ask-bid z dokładnego znacznika źródłowej świecy UTC."""
        repository = app.MarketDataRepository()
        opened_at_utc = datetime(
            2026, 1, 15, 12, 34, tzinfo=timezone.utc
        )
        connection = Mock()
        cursor = Mock()
        connection.cursor.return_value = cursor
        cursor.fetchall.return_value = [
            (Decimal("1.10040"), Decimal("1.10060"))
        ]

        with patch(
            "app.mysql.connector.connect", return_value=connection
        ):
            spread = repository.fetch_ibkr_spread(
                "EUR/USD", int(opened_at_utc.timestamp())
            )

        self.assertEqual(spread, Decimal("0.00020"))
        query, parameters = cursor.execute.call_args.args
        self.assertIn("FROM candles_IBKR", query)
        self.assertIn("DATE_SUB", query)
        self.assertEqual(
            parameters, ("EUR/USD", datetime(2026, 1, 15, 12, 34))
        )

    def test_spread_returns_none_when_source_quotes_are_missing(self) -> None:
        """Brak świecy dokładnego czasu oznacza nieudane sprawdzenie sygnału."""
        repository = app.MarketDataRepository()
        connection = Mock()
        cursor = Mock()
        connection.cursor.return_value = cursor
        cursor.fetchall.return_value = []

        with patch(
            "app.mysql.connector.connect", return_value=connection
        ):
            spread = repository.fetch_ibkr_spread("EUR/USD", 1_800_000_000)

        self.assertIsNone(spread)

    def test_ibkr_candle_is_upserted_with_warsaw_timestamp_and_quotes(self) -> None:
        """Zapis obejmuje kwotowania i oba warianty czasu letniego w Polsce."""
        cases = (
            (
                datetime(2026, 1, 15, 12, 34, tzinfo=timezone.utc),
                datetime(2026, 1, 15, 13, 34),
                60,
            ),
            (
                datetime(2026, 7, 15, 12, 34, tzinfo=timezone.utc),
                datetime(2026, 7, 15, 14, 34),
                120,
            ),
        )
        for utc_datetime, expected_local_datetime, expected_offset in cases:
            with self.subTest(utc_datetime=utc_datetime):
                repository = app.MarketDataRepository()
                candle = app.IBKRCandleRecord(
                    symbol="EUR/USD",
                    datetime=utc_datetime,
                    open=Decimal("1.10000"),
                    high=Decimal("1.10100"),
                    low=Decimal("1.09900"),
                    close=Decimal("1.10050"),
                    volume=None,
                    bid=Decimal("1.10040"),
                    ask=Decimal("1.10060"),
                )
                connection = Mock()
                cursor = Mock()
                connection.cursor.return_value = cursor

                with patch.object(
                    app.mysql.connector, "connect", return_value=connection
                ), patch.object(
                    repository, "_is_market_open", return_value=True
                ), patch.object(
                    repository.signal_potential_calculator, "update_pending"
                ), patch("app.TransactionTracker") as transaction_tracker:
                    self.assertEqual(
                        repository.save_ibkr_candle(candle), (True, 0)
                    )

                insert_sql, insert_values = next(
                    call.args
                    for call in cursor.execute.call_args_list
                    if "INSERT INTO candles_IBKR" in call.args[0]
                )
                self.assertIn("INSERT INTO candles_IBKR", insert_sql)
                self.assertIn("bid = COALESCE(VALUES(bid), bid)", insert_sql)
                self.assertIn("ask = COALESCE(VALUES(ask), ask)", insert_sql)
                self.assertNotIn(
                    "insert_date = VALUES(insert_date)", insert_sql
                )
                self.assertEqual(insert_values[1], expected_local_datetime)
                self.assertEqual(insert_values[7:9], (
                    Decimal("1.10040"),
                    Decimal("1.10060"),
                ))
                self.assertEqual(insert_values[9], expected_offset)
                transaction_tracker.return_value.process_candles.assert_called_once_with(
                    cursor, [candle]
                )
                connection.commit.assert_called_once()
                connection.close.assert_called_once()

    def test_ibkr_candle_verification_matches_the_complete_record(self) -> None:
        """Weryfikacja potwierdza tylko świecę o dokładnych danych i czasie."""
        repository = app.MarketDataRepository()
        candle = app.IBKRCandleRecord(
            symbol="EUR/USD",
            datetime=datetime(2026, 1, 15, 12, 34, tzinfo=timezone.utc),
            open=Decimal("1.10000"),
            high=Decimal("1.10100"),
            low=Decimal("1.09900"),
            close=Decimal("1.10050"),
            volume=Decimal("10"),
            bid=Decimal("1.10040"),
            ask=Decimal("1.10060"),
        )
        connection = Mock()
        cursor = Mock()
        connection.cursor.return_value = cursor
        cursor.fetchone.return_value = (1,)

        with patch(
            "app.mysql.connector.connect", return_value=connection
        ):
            self.assertTrue(repository.has_ibkr_candle(candle))

        query, parameters = cursor.execute.call_args.args
        self.assertIn("volume <=> %s", query)
        self.assertIn("bid <=> %s", query)
        self.assertEqual(parameters[0], "EUR/USD")
        self.assertEqual(parameters[1], datetime(2026, 1, 15, 13, 34))
        self.assertEqual(parameters[2], 60)
        self.assertEqual(parameters[3:], (
            candle.open,
            candle.high,
            candle.low,
            candle.close,
            candle.volume,
            candle.bid,
            candle.bid,
            candle.ask,
            candle.ask,
        ))
        self.assertIn("%s IS NULL OR bid <=> %s", query)
        cursor.close.assert_called_once()
        connection.close.assert_called_once()

    def test_latest_ibkr_candle_times_are_returned_as_utc(self) -> None:
        """Repozytorium odtwarza UTC z lokalnego czasu i offsetu rekordu."""
        repository = app.MarketDataRepository()
        connection = Mock()
        cursor = Mock()
        connection.cursor.return_value = cursor
        cursor.fetchall.return_value = [
            ("EUR/USD", datetime(2026, 1, 15, 13, 34)),
        ]

        with patch(
            "app.mysql.connector.connect", return_value=connection
        ):
            latest = repository.fetch_latest_ibkr_candle_times()

        self.assertEqual(
            latest,
            {"EUR/USD": datetime(2026, 1, 15, 13, 34, tzinfo=timezone.utc)},
        )
        self.assertIn("TIMESTAMPADD", cursor.execute.call_args.args[0])
        connection.close.assert_called_once()

    def test_latest_ibkr_candle_time_filters_by_symbol(self) -> None:
        """Kursor pojedynczego instrumentu wykonuje indeksowane zapytanie."""
        repository = app.MarketDataRepository()
        connection = Mock()
        cursor = Mock()
        connection.cursor.return_value = cursor
        cursor.fetchone.return_value = (datetime(2026, 1, 15, 13, 34),)

        with patch(
            "app.mysql.connector.connect", return_value=connection
        ):
            latest = repository.fetch_latest_ibkr_candle_time("EUR/USD")

        self.assertEqual(
            latest,
            datetime(2026, 1, 15, 13, 34, tzinfo=timezone.utc),
        )
        self.assertIn("WHERE symbol = %s", cursor.execute.call_args.args[0])
        self.assertEqual(cursor.execute.call_args.args[1], ("EUR/USD",))
        connection.close.assert_called_once()

    def test_latest_ibkr_candle_endpoint_returns_unix_seconds(self) -> None:
        """Endpoint synchronizacji zwraca kursor UTC albo zero."""
        request = Mock()
        request.app.state.repository.fetch_latest_ibkr_candle_time.return_value = (
            datetime(2026, 1, 15, 12, 34, tzinfo=timezone.utc)
        )

        response = app.fetch_latest_ibkr_candle_time(
            request=request,
            symbol="EUR/USD",
        )

        self.assertEqual(
            response.body,
            f"{int(datetime(2026, 1, 15, 12, 34, tzinfo=timezone.utc).timestamp())}\n"
            .encode(),
        )
        request.app.state.repository.fetch_latest_ibkr_candle_time.assert_called_once_with(
            "EUR/USD"
        )

    def test_ibkr_verification_endpoint_returns_the_persisted_status(self) -> None:
        """Endpoint weryfikacyjny przekazuje dokładną świecę do repozytorium."""
        candle = app.IBKRCandleRecord(
            symbol="EUR/USD",
            datetime=datetime(2026, 1, 15, 12, 34, tzinfo=timezone.utc),
            open=Decimal("1.10000"),
            high=Decimal("1.10100"),
            low=Decimal("1.09900"),
            close=Decimal("1.10050"),
        )
        request = Mock()
        request.app.state.repository.has_ibkr_candle.return_value = True

        response = app.verify_ibkr_candle(candle, request)

        self.assertEqual(response.body, b"1\n")
        request.app.state.repository.has_ibkr_candle.assert_called_once_with(
            candle
        )

    def test_ibkr_watchdog_counts_only_completed_session_minutes(self) -> None:
        """Watchdog pomija bieżącą świecę i liczy wyłącznie minuty sesji."""
        last_saved = datetime(2026, 11, 18, 15, 4, tzinfo=timezone.utc)
        now = datetime(2026, 11, 18, 15, 10, 30, tzinfo=timezone.utc)

        missing_minutes = app.IBKRCandleFreshnessMonitor._missing_expected_minutes(
            "EUR/USD",
            last_saved,
            now,
            maximum_count=3,
        )

        self.assertEqual(
            missing_minutes,
            [
                datetime(2026, 11, 18, 15, 8, tzinfo=timezone.utc),
                datetime(2026, 11, 18, 15, 7, tzinfo=timezone.utc),
                datetime(2026, 11, 18, 15, 6, tzinfo=timezone.utc),
            ],
        )

    def test_ibkr_watchdog_logs_stale_symbols_once_per_incident(self) -> None:
        """Monitor raportuje przekroczenie progu, nie powtarzając alarmu."""
        now = datetime(2026, 11, 18, 15, 10, 30, tzinfo=timezone.utc)
        latest_time = datetime(2026, 11, 18, 15, 8, tzinfo=timezone.utc)
        repository = Mock()
        repository.fetch_latest_ibkr_candle_times.return_value = {
            symbol: latest_time
            for symbol in app.get_monitored_symbols()
        }
        repository.fetch_latest_ibkr_candle_times.return_value["EUR/USD"] = (
            datetime(2026, 11, 18, 15, 4, tzinfo=timezone.utc)
        )
        monitor = app.IBKRCandleFreshnessMonitor(repository)

        with self.assertLogs(app.logger, level="ERROR") as captured_logs:
            monitor.check_once(now=now)
            monitor.check_once(now=now)

        self.assertEqual(monitor._stale_symbols, {"EUR/USD"})
        self.assertEqual(len(captured_logs.records), 1)
        self.assertIn("EUR/USD", captured_logs.output[0])

    def test_ibkr_post_commit_strategy_error_is_marked_as_partial_save(self) -> None:
        """Awaria po commicie zwraca jednoznaczny status trwałego zapisu."""
        candle = app.IBKRCandleRecord(
            symbol="AAPL",
            datetime=datetime(2026, 1, 15, 15, 34, tzinfo=timezone.utc),
            open=Decimal("250.00"),
            high=Decimal("251.00"),
            low=Decimal("249.00"),
            close=Decimal("250.50"),
        )
        request = Mock()
        request.app.state.strategy_ready = True
        request.app.state.eurusd_strategy = Mock()
        request.app.state.grok45_v2_candles = []
        request.app.state.repository._is_market_open.return_value = True
        request.app.state.repository.save_ibkr_candle.return_value = (True, 0)

        with patch(
            "app._process_human_reference_candle",
            side_effect=RuntimeError("test strategy failure"),
        ):
            response = app._process_live_ibkr_candle(candle, request)

        self.assertEqual(response.status_code, 503)
        self.assertEqual(response.body, b"IBKR_PARTIAL\n1\n0")

    def test_ibkr_endpoint_runs_the_live_strategy_pipeline(self) -> None:
        """Endpoint IBKR przekazuje zamkniętą świecę do logiki strategii."""
        candle = app.IBKRCandleRecord(
            symbol="EUR/USD",
            datetime=datetime(2026, 1, 15, 12, 34, tzinfo=timezone.utc),
            open=Decimal("1.10000"),
            high=Decimal("1.10100"),
            low=Decimal("1.09900"),
            close=Decimal("1.10050"),
        )
        request = Mock()
        expected_response = app.Response(content="1\n0\n")

        with patch(
            "app._process_live_ibkr_candle",
            return_value=expected_response,
        ) as process_candle:
            response = app.save_ibkr_candle(candle, request)

        self.assertEqual(response.body, b"1\n0\n")
        process_candle.assert_called_once_with(candle, request)

    def test_ibkr_endpoint_accepts_other_monitored_products(self) -> None:
        """Endpoint IBKR pozwala zapisywać pozostałe aktywne instrumenty."""
        candle = app.IBKRCandleRecord(
            symbol="AAPL",
            datetime=datetime(2026, 1, 15, 15, 34, tzinfo=timezone.utc),
            open=Decimal("250.00"),
            high=Decimal("251.00"),
            low=Decimal("249.00"),
            close=Decimal("250.50"),
        )
        request = Mock()

        with patch(
            "app._process_live_ibkr_candle",
            return_value=app.Response(content="1\n0\n"),
        ) as process_candle:
            response = app.save_ibkr_candle(candle, request)

        self.assertEqual(response.body, b"1\n0\n")
        process_candle.assert_called_once_with(candle, request)

    def test_ibkr_batch_deduplicates_before_bulk_upsert(self) -> None:
        """Paczka zapisuje unikalne znaczniki czasu jednym zapytaniem."""
        repository = app.MarketDataRepository()
        candle = app.IBKRCandleRecord(
            symbol="EUR/USD",
            datetime=datetime(2026, 1, 15, 12, 34, tzinfo=timezone.utc),
            open=Decimal("1.10000"),
            high=Decimal("1.10100"),
            low=Decimal("1.09900"),
            close=Decimal("1.10050"),
        )
        duplicate = candle.model_copy(
            update={"close": Decimal("1.10060")}
        )
        connection = Mock()
        cursor = Mock()
        connection.cursor.return_value = cursor

        with patch.object(
            app.mysql.connector, "connect", return_value=connection
        ), patch.object(
            repository, "_is_market_open", return_value=True
        ), patch.object(
            repository.signal_potential_calculator, "update_pending"
        ), patch("app.TransactionTracker"):
            saved_count = repository.save_ibkr_candles([candle, duplicate])

        self.assertEqual(saved_count, 1)
        self.assertEqual(cursor.executemany.call_count, 2)
        insert_sql, insert_values = cursor.executemany.call_args_list[1].args
        self.assertIn("INSERT INTO candles_IBKR", insert_sql)
        self.assertIn("ON DUPLICATE KEY UPDATE", insert_sql)
        self.assertNotIn("insert_date = VALUES(insert_date)", insert_sql)
        self.assertEqual(len(insert_values), 1)
        self.assertEqual(insert_values[0][5], Decimal("1.10060"))
        connection.commit.assert_called_once()
        connection.close.assert_called_once()

    def test_ibkr_batch_endpoint_uses_the_batch_repository_method(self) -> None:
        """Endpoint paczkowy zapisuje świece bez uruchamiania strategii."""
        candle = app.IBKRCandleRecord(
            symbol="EUR/USD",
            datetime=datetime(2026, 1, 15, 12, 34, tzinfo=timezone.utc),
            open=Decimal("1.10000"),
            high=Decimal("1.10100"),
            low=Decimal("1.09900"),
            close=Decimal("1.10050"),
        )
        batch = app.IBKRCandleBatch(candles=[candle])
        request = Mock()
        request.app.state.repository.save_ibkr_candles.return_value = 1

        with patch(
            "app._process_human_reference_candle"
        ) as process_reference:
            response = app.save_ibkr_candle_batch(batch, request)

        self.assertEqual(response.body, b"1\n")
        request.app.state.repository.save_ibkr_candles.assert_called_once_with(
            [candle]
        )
        process_reference.assert_not_called()

    def test_legacy_candle_upsert_uses_database_insert_date_default(self) -> None:
        """Zapis historyczny korzysta z domyślnego czasu bazy i go nie aktualizuje."""
        repository = app.MarketDataRepository()
        candle = app.CandleRecord(
            symbol="ES",
            datetime=datetime(2026, 1, 15, 12, 34, tzinfo=timezone.utc),
            open=Decimal("250.00"),
            high=Decimal("251.00"),
            low=Decimal("249.00"),
            close=Decimal("250.50"),
        )
        connection = Mock()
        cursor = Mock()
        connection.cursor.return_value = cursor

        with patch.object(
            app.mysql.connector, "connect", return_value=connection
        ), patch.object(repository, "_is_market_open", return_value=True):
            saved = repository.save_candles([candle])

        insert_sql = next(
            call.args[0]
            for call in cursor.executemany.call_args_list
            if "INSERT INTO candles\n" in call.args[0]
        )
        self.assertEqual(saved[1], 1)
        self.assertIn("ON DUPLICATE KEY UPDATE", insert_sql)
        self.assertNotIn("insert_date", insert_sql)
        connection.commit.assert_called_once()


class IBKRCandleReportTests(unittest.TestCase):
    """Weryfikuje stronicowany odczyt świec IBKR."""

    def test_report_reads_the_ibkr_table(self) -> None:
        """Raport pobiera i formatuje wiersze z candles_IBKR."""
        repository = app.MarketDataRepository()
        connection = Mock()
        cursor = Mock()
        connection.cursor.return_value = cursor
        cursor.fetchall.return_value = [
            (
                "EUR/USD",
                datetime(2026, 1, 15, 13, 34),
                Decimal(
                    str(
                        int(
                            datetime(
                                2026, 1, 15, 12, 34, 56, tzinfo=timezone.utc
                            ).timestamp()
                        )
                    )
                ),
                "1.10000",
                "1.10100",
                "1.09900",
                "1.10050",
                None,
                None,
                None,
            )
        ]

        with patch.object(
            app.mysql.connector, "connect", return_value=connection
        ):
            rows, has_next_page = repository.fetch_ibkr_candle_page(0)

        query = cursor.execute.call_args.args[0]
        self.assertIn("FROM candles_IBKR", query)
        self.assertIn("UNIX_TIMESTAMP(insert_date)", query)
        self.assertIn("CAST(bid AS CHAR)", query)
        self.assertIn("CAST(ask AS CHAR)", query)
        self.assertEqual(
            rows,
            [
                (
                    "EUR/USD",
                    "2026-01-15 13:34:00",
                    "2026-01-15 13:34:56",
                    "1.10000",
                    "1.10100",
                    "1.09900",
                    "1.10050",
                    "",
                    "",
                    "",
                )
            ],
        )
        self.assertFalse(has_next_page)
        connection.close.assert_called_once()

    def test_report_endpoint_returns_tsv_and_pagination_flag(self) -> None:
        """Endpoint raportu przekazuje stronę IBKR i zwraca TSV."""
        request = Mock()
        request.app.state.repository.fetch_ibkr_candle_page.return_value = (
            [
                (
                    "EUR/USD",
                    "2026-01-15 13:34:00",
                    "2026-01-15 13:34:56",
                    "1.10000",
                    "1.10100",
                    "1.09900",
                    "1.10050",
                    "",
                    "1.10040",
                    "1.10060",
                )
            ],
            True,
        )

        response = app.ibkr_candle_report(request, page=0)

        self.assertEqual(
            response.body,
            b"1\nEUR/USD\t2026-01-15 13:34:00\t2026-01-15 13:34:56"
            b"\t1.10000\t1.10100"
            b"\t1.09900\t1.10050\t\t1.10040\t1.10060",
        )
        request.app.state.repository.fetch_ibkr_candle_page.assert_called_once_with(
            0
        )


class CTraderCandleReportTests(unittest.TestCase):
    """Weryfikuje stronicowany odczyt świec wyłącznie z cTrader."""

    def test_report_reads_only_ctrader_table_and_applies_filters(self) -> None:
        """Raport formatuje świece cTrader i zachowuje brakujące dane jako puste."""
        repository = app.MarketDataRepository()
        connection = Mock()
        cursor = Mock()
        connection.cursor.return_value = cursor
        cursor.fetchall.return_value = [
            (
                "EUR/USD",
                "M1",
                datetime(2026, 1, 15, 13, 34),
                Decimal(
                    str(
                        int(
                            datetime(
                                2026, 1, 15, 12, 34, 56, tzinfo=timezone.utc
                            ).timestamp()
                        )
                    )
                ),
                "1.10000",
                "1.10100",
                "1.09900",
                "1.10050",
                None,
                "BID",
                None,
                None,
                "demo",
            )
        ]

        with patch.object(
            app.mysql.connector, "connect", return_value=connection
        ):
            rows, has_next_page = repository.fetch_ctrader_candle_page(
                2, "EUR/USD", "M1"
            )

        query, parameters = cursor.execute.call_args.args
        self.assertIn("FROM candles_cTrader", query)
        self.assertNotIn("candles_IBKR", query)
        self.assertIn("symbol = %s", query)
        self.assertIn("timeframe = %s", query)
        self.assertIn("TIMESTAMPADD(MINUTE, -utc_offset_minutes, datetime)", query)
        self.assertEqual(parameters, ("EUR/USD", "M1", 21, 40))
        self.assertEqual(
            rows,
            [
                (
                    "EUR/USD",
                    "M1",
                    "2026-01-15 13:34:00",
                    "2026-01-15 13:34:56",
                    "1.10000",
                    "1.10100",
                    "1.09900",
                    "1.10050",
                    "",
                    "BID",
                    "",
                    "",
                    "demo",
                )
            ],
        )
        self.assertFalse(has_next_page)
        connection.close.assert_called_once()

    def test_filter_options_are_built_from_ctrader_rows(self) -> None:
        """Opcje instrumentu i interwału pochodzą z candles_cTrader."""
        repository = app.MarketDataRepository()
        connection = Mock()
        cursor = Mock()
        connection.cursor.return_value = cursor
        cursor.fetchall.return_value = [("EUR/USD", "M1"), ("US500", "M5")]

        with patch.object(
            app.mysql.connector, "connect", return_value=connection
        ):
            options = repository.fetch_ctrader_candle_filter_options()

        query = cursor.execute.call_args.args[0]
        self.assertIn("FROM candles_cTrader", query)
        self.assertNotIn("candles_IBKR", query)
        self.assertEqual(options, [("EUR/USD", "M1"), ("US500", "M5")])
        connection.close.assert_called_once()

    def test_empty_ctrader_report_does_not_use_ibkr_as_fallback(self) -> None:
        """Pusty wynik cTrader pozostaje pusty i nie odpytuje raportu IBKR."""
        request = Mock()
        request.app.state.repository.fetch_ctrader_candle_page.return_value = (
            [],
            False,
        )

        response = app.ctrader_candle_report(
            request, page=0, symbol=None, timeframe=None
        )

        self.assertEqual(response.body, b"0")
        request.app.state.repository.fetch_ctrader_candle_page.assert_called_once_with(
            0, None, None
        )
        request.app.state.repository.fetch_ibkr_candle_page.assert_not_called()


class CandleInsertDateMigrationTests(unittest.TestCase):
    """Sprawdza migrację, która nie przypisuje fikcyjnych czasów starym świecom."""

    def test_migration_adds_nullable_column_and_database_default(self) -> None:
        """Stare rekordy pozostają NULL, a nowe otrzymują czas z bazy."""
        cursor = Mock()
        cursor.fetchone.side_effect = [None, None]

        app.MarketDataRepository()._migrate_candle_insert_date(cursor)

        executed_sql = [call.args[0] for call in cursor.execute.call_args_list]
        self.assertEqual(len(executed_sql), 6)
        self.assertTrue(
            all(
                "ADD COLUMN insert_date TIMESTAMP(6) NULL DEFAULT NULL"
                in query
                for query in executed_sql
                if "ADD COLUMN" in query
            )
        )
        self.assertEqual(
            sum(
                "SET DEFAULT (CURRENT_TIMESTAMP(6))" in query
                for query in executed_sql
            ),
            2,
        )
        self.assertFalse(any("UPDATE " in query for query in executed_sql))

    def test_existing_insert_date_column_is_not_duplicated_or_rewritten(self) -> None:
        """Pominięta zostaje kolumna, która już ma domyślny czas zapisu."""
        cursor = Mock()
        cursor.fetchone.side_effect = [
            ("insert_date", "timestamp(6)", "YES", "", "CURRENT_TIMESTAMP(6)", ""),
            ("insert_date", "timestamp(6)", "YES", "", "CURRENT_TIMESTAMP(6)", ""),
        ]

        app.MarketDataRepository()._migrate_candle_insert_date(cursor)

        self.assertEqual(cursor.execute.call_count, 2)
        self.assertTrue(
            all(
                "SHOW COLUMNS" in call.args[0]
                for call in cursor.execute.call_args_list
            )
        )

    def test_comparison_report_returns_exact_ibkr_minus_source_differences(self) -> None:
        """Zwraca czas i różnice dopasowanej świecy bez symbolu w etykiecie."""
        repository = app.MarketDataRepository()
        connection = Mock()
        cursor = Mock()
        connection.cursor.return_value = cursor
        cursor.fetchall.return_value = [
            (
                "EUR/USD",
                datetime(2026, 1, 15, 13, 34),
                Decimal("1.10010"),
                Decimal("1.10120"),
                Decimal("1.09900"),
                Decimal("1.10060"),
                Decimal("100"),
                Decimal("1.10055"),
                Decimal("1.10065"),
                Decimal("1.10000"),
                Decimal("1.10100"),
                Decimal("1.09910"),
                Decimal("1.10060"),
                None,
                None,
                None,
            )
        ]

        with patch.object(
            app.mysql.connector, "connect", return_value=connection
        ):
            rows, has_next_page = repository.fetch_candle_comparison_page(
                0, "twelve_data", "EUR/USD"
            )

        query = cursor.execute.call_args.args[0]
        self.assertIn("FROM candles_IBKR", query)
        self.assertIn("INNER JOIN `candles` AS comparison", query)
        self.assertNotIn("LEFT JOIN", query)
        self.assertIn("HAVING COUNT(comparison.datetime) = 1", query)
        self.assertLess(query.index("HAVING"), query.index("ORDER BY"))
        self.assertLess(query.index("ORDER BY"), query.index("LIMIT"))
        self.assertIn(
            "DATE_SUB(comparison.datetime, "
            "INTERVAL comparison.utc_offset_minutes MINUTE) = "
            "DATE_SUB(ibkr.datetime, INTERVAL ibkr.utc_offset_minutes MINUTE)",
            query,
        )
        self.assertIn(
            "WHERE ibkr.utc_offset_minutes BETWEEN -840 AND 840",
            query,
        )
        self.assertNotIn("insert_date", query.lower())
        self.assertEqual(
            cursor.execute.call_args.args[1], ("EUR/USD", 21, 0)
        )
        self.assertEqual(
            rows,
            [
                (
                    "2026-01-15 13:34:00 UTC",
                    "0.00010",
                    "0.00020",
                    "-0.00010",
                    "0.00000",
                    "",
                    "",
                )
            ],
        )
        self.assertFalse(has_next_page)
        connection.close.assert_called_once()

    def test_comparison_paginates_newest_unique_matches_after_filtering(self) -> None:
        """Pobiera 20 najnowszych dopasowań, a starsze zostawia na kolejną stronę."""
        repository = app.MarketDataRepository()
        connection = Mock()
        cursor = Mock()
        connection.cursor.return_value = cursor
        cursor.fetchall.return_value = [
            (
                "AAPL",
                datetime(2026, 1, 15, 13, 34 - index),
                Decimal("100"),
                Decimal("101"),
                Decimal("99"),
                Decimal("100"),
                None,
                None,
                None,
                Decimal("99"),
                Decimal("100"),
                Decimal("98"),
                Decimal("99"),
                None,
                None,
                None,
            )
            for index in range(21)
        ]

        with patch.object(
            app.mysql.connector, "connect", return_value=connection
        ):
            rows, has_next_page = repository.fetch_candle_comparison_page(
                0, "twelve_data", "AAPL"
            )

        self.assertEqual(len(rows), 20)
        self.assertTrue(has_next_page)
        self.assertEqual(rows[0][0], "2026-01-15 13:34:00 UTC")
        self.assertEqual(rows[-1][0], "2026-01-15 13:15:00 UTC")
        self.assertEqual(cursor.execute.call_args.args[1], ("AAPL", 21, 0))

    def test_missing_comparison_candle_is_excluded_from_the_report(self) -> None:
        """Wiersze bez świecy źródłowej są odrzucane przed paginacją."""
        repository = app.MarketDataRepository()
        connection = Mock()
        cursor = Mock()
        connection.cursor.return_value = cursor
        cursor.fetchall.return_value = []

        with patch.object(
            app.mysql.connector, "connect", return_value=connection
        ):
            rows, has_next_page = repository.fetch_candle_comparison_page(
                0, "twelve_data"
            )

        self.assertEqual(rows, [])
        self.assertFalse(has_next_page)
        query = cursor.execute.call_args.args[0]
        self.assertIn("INNER JOIN `candles` AS comparison", query)
        self.assertIn("HAVING COUNT(comparison.datetime) = 1", query)

    def test_ambiguous_source_matches_are_not_compared(self) -> None:
        """Wieloznaczne pary są odrzucane przez warunek unikalnego dopasowania."""
        repository = app.MarketDataRepository()
        connection = Mock()
        cursor = Mock()
        connection.cursor.return_value = cursor
        cursor.fetchall.return_value = []

        with patch.object(
            app.mysql.connector, "connect", return_value=connection
        ):
            rows, _ = repository.fetch_candle_comparison_page(0, "twelve_data")

        self.assertEqual(rows, [])
        query = cursor.execute.call_args.args[0]
        self.assertIn("HAVING COUNT(comparison.datetime) = 1", query)

    def test_spread_difference_requires_quotes_from_both_sources(self) -> None:
        """Spread jest Ask-Bid po obu stronach, a nie OHLC ani wartość domyślna."""
        self.assertEqual(
            app._format_candle_spread_difference(
                Decimal("1.10000"),
                Decimal("1.10020"),
                Decimal("1.09990"),
                Decimal("1.10020"),
            ),
            "-0.00010",
        )
        self.assertEqual(
            app._format_candle_spread_difference(
                Decimal("1.10000"),
                Decimal("1.10020"),
                Decimal("1.10000"),
                Decimal("1.10020"),
            ),
            "0.00000",
        )
        self.assertEqual(
            app._format_candle_spread_difference(
                Decimal("1.10000"), None, Decimal("1.09990"), Decimal("1.10020")
            ),
            "",
        )

    def test_large_volume_difference_keeps_all_decimal_digits(self) -> None:
        """Różnica dużych wartości DECIMAL nie podlega zaokrągleniu kontekstu."""
        self.assertEqual(
            app._format_candle_difference(
                Decimal("99999999999999999999.9999999999"),
                Decimal("1.0000000000"),
            ),
            "99999999999999999998.9999999999",
        )

    def test_supported_quote_source_uses_real_bid_ask_columns(self) -> None:
        """Źródło z kwotowaniami zwraca różnicę spreadów z pól bid i ask."""
        repository = app.MarketDataRepository()
        connection = Mock()
        cursor = Mock()
        connection.cursor.return_value = cursor
        cursor.fetchall.return_value = [
            (
                "EUR/USD",
                datetime(2026, 1, 15, 13, 34),
                Decimal("1.10010"),
                Decimal("1.10120"),
                Decimal("1.09900"),
                Decimal("1.10060"),
                Decimal("100"),
                Decimal("1.10000"),
                Decimal("1.10020"),
                Decimal("1.10000"),
                Decimal("1.10100"),
                Decimal("1.09910"),
                Decimal("1.10060"),
                Decimal("100"),
                Decimal("1.09990"),
                Decimal("1.10020"),
            )
        ]
        quote_source = {
            "name": "Źródło testowe",
            "table": "candles_with_quotes",
            "has_bid_ask": True,
            "volume_comparable": True,
        }

        with patch.dict(
            app.CANDLE_COMPARISON_SOURCES, {"quote_source": quote_source}
        ), patch.object(
            app.mysql.connector, "connect", return_value=connection
        ):
            rows, _ = repository.fetch_candle_comparison_page(0, "quote_source")

        query = cursor.execute.call_args.args[0]
        self.assertIn("INNER JOIN `candles_with_quotes` AS comparison", query)
        self.assertIn("MIN(comparison.bid)", query)
        self.assertIn("MIN(comparison.ask)", query)
        self.assertEqual(rows[0][-2], "0")
        self.assertEqual(rows[0][-1], "-0.00010")

    def test_comparison_instrument_catalog_lists_unique_matches(self) -> None:
        """Lista instrumentów ogranicza się do unikalnie dopasowanych świec."""
        repository = app.MarketDataRepository()
        connection = Mock()
        cursor = Mock()
        connection.cursor.return_value = cursor
        cursor.fetchall.return_value = [("AAPL",), ("EUR/USD",)]

        with patch.object(
            app.mysql.connector, "connect", return_value=connection
        ):
            instruments = repository.fetch_candle_comparison_instruments(
                "twelve_data"
            )

        self.assertEqual(instruments, ["AAPL", "EUR/USD"])
        query = cursor.execute.call_args.args[0]
        self.assertIn("SELECT DISTINCT available.symbol", query)
        self.assertIn("INNER JOIN `candles` AS comparison", query)
        self.assertIn("HAVING COUNT(comparison.datetime) = 1", query)
        self.assertIn("ORDER BY available.symbol ASC", query)

    def test_unknown_volume_units_are_not_compared(self) -> None:
        """Nie zestawia wolumenów liczbowych, gdy ich jednostki są nieznane."""
        repository = app.MarketDataRepository()
        connection = Mock()
        cursor = Mock()
        connection.cursor.return_value = cursor
        cursor.fetchall.return_value = [
            (
                "AAPL",
                datetime(2026, 1, 15, 13, 34),
                Decimal("100"),
                Decimal("101"),
                Decimal("99"),
                Decimal("100"),
                Decimal("1200"),
                None,
                None,
                Decimal("100"),
                Decimal("101"),
                Decimal("99"),
                Decimal("100"),
                Decimal("900"),
                None,
                None,
            )
        ]

        with patch.object(
            app.mysql.connector, "connect", return_value=connection
        ):
            rows, _ = repository.fetch_candle_comparison_page(0, "twelve_data")

        self.assertEqual(rows[0][5], "")

    def test_comparison_source_catalog_lists_only_supported_source(self) -> None:
        """Katalog nie pokazuje źródeł, których aplikacja nie obsługuje."""
        response = app.candle_comparison_sources()

        self.assertEqual(
            response.body.decode("utf-8"),
            "ctrader\tcTrader (ES ↔ US500 CFD)\t1\t0\n"
            "twelve_data\tTwelve Data\t0\t0",
        )

    def test_comparison_instruments_endpoint_returns_available_symbols(self) -> None:
        """Endpoint instrumentów zachowuje wskazane źródło."""
        request = Mock()
        request.app.state.repository.fetch_candle_comparison_instruments.return_value = [
            "AAPL",
            "EUR/USD",
        ]

        response = app.candle_comparison_instruments(
            request, source="twelve_data"
        )

        self.assertEqual(response.body, b"AAPL\nEUR/USD")
        request.app.state.repository.fetch_candle_comparison_instruments.assert_called_once_with(
            "twelve_data"
        )

    def test_comparison_endpoint_passes_instrument_filter(self) -> None:
        """Raport przekazuje instrument do zapytania bez gubienia źródła."""
        request = Mock()
        request.app.state.repository.fetch_candle_comparison_page.return_value = (
            [
                (
                    "2026-01-15 13:34:00 UTC",
                    "0.00010",
                    "0.00020",
                    "-0.00010",
                    "0.00000",
                    "",
                    "",
                )
            ],
            False,
        )

        response = app.candle_comparison_report(
            request, source="twelve_data", page=0, instrument="EUR/USD"
        )

        self.assertEqual(
            response.body,
            b"0\n2026-01-15 13:34:00 UTC"
            b"\t0.00010\t0.00020\t-0.00010\t0.00000\t\t",
        )
        request.app.state.repository.fetch_candle_comparison_page.assert_called_once_with(
            0, "twelve_data", "EUR/USD"
        )

    def test_comparison_endpoint_rejects_unavailable_source(self) -> None:
        """Nieobsługiwane źródło nie wykonuje zapytania do repozytorium."""
        request = Mock()

        with self.assertRaises(app.HTTPException) as raised:
            app.candle_comparison_report(
                request, source="not_configured", page=0
            )

        self.assertEqual(raised.exception.status_code, 404)
        request.app.state.repository.fetch_candle_comparison_page.assert_not_called()


if __name__ == "__main__":
    unittest.main()

"""Sprawdza filtrowanie, paginację i podsumowania raportu transakcji."""

from __future__ import annotations

import os
import sqlite3
import sys
from datetime import date, datetime, time, timezone
from decimal import Decimal
from pathlib import Path
from types import SimpleNamespace
from urllib.parse import unquote
from unittest.mock import Mock, patch

import pytest
from pydantic import ValidationError

os.environ.setdefault("MYSQL_HOST", "localhost")
os.environ.setdefault("MYSQL_USER", "test")
os.environ.setdefault("MYSQL_PASSWORD", "test")
os.environ.setdefault("MYSQL_DATABASE", "test")
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import app  # noqa: E402


def test_transaction_export_catalog_uses_consistent_metric_labels() -> None:
    """Udostępnia nowe etykiety metryk używane w generatorze i raporcie PDF."""
    catalog_lines = app.transaction_export_catalog().body.decode("utf-8").splitlines()
    metrics = {
        key: unquote(label)
        for kind, key, label, _color in (
            line.split("\t") for line in catalog_lines
        )
        if kind == "metric"
    }

    assert {
        "deal_20": "Wartość najwyższego sygnału na interwale 20 min",
        "deal_60": "Wartość najwyższego sygnału na interwale 60 min",
        "saldo_20_aggr_candles": "Najwyższe saldo sygnału (20 min)",
        "saldo_60_aggr_candles": "Najwyższe saldo sygnału (60 min)",
        "average_saldo_20_minutes_100zl": "Wartość średniego salda (20 min)",
        "average_saldo_60_minutes_100zl": "Wartość średniego salda (60 min)",
    } == {key: metrics[key] for key in (
        "deal_20",
        "deal_60",
        "saldo_20_aggr_candles",
        "saldo_60_aggr_candles",
        "average_saldo_20_minutes_100zl",
        "average_saldo_60_minutes_100zl",
    )}


def test_repository_returns_signal_datetime_and_ids_as_report_columns() -> None:
    """Udostępnia czas sygnału oraz identyfikatory obu rekordów."""
    repository = app.MarketDataRepository.__new__(app.MarketDataRepository)
    repository.database_settings = {}
    connection = Mock()
    cursor = Mock()
    connection.cursor.return_value = cursor
    cursor.fetchall.return_value = [
        (datetime(2026, 11, 1, 8, 30), 5184, 992, "EUR/USD", 1)
    ]

    with patch("app.mysql.connector.connect", return_value=connection):
        rows, summary, has_next_page, page_count = (
            repository.fetch_transaction_report_page(
                date(2026, 11, 1),
                date(2026, 11, 2),
                0,
                [
                    "signal_datetime",
                    "signal_id",
                    "transaction_id",
                    "product",
                ],
                {},
            )
        )

    query, values = cursor.execute.call_args.args
    assert "SELECT s.`datetime`, s.id, t.id, s.product" in query
    assert "TIME(s.`datetime`)" not in query
    assert rows == [["2026-11-01 08:30:00.000000", "5184", "992", "EUR/USD"]]
    assert summary == ["", "", "", "", "", "", ""]
    assert not has_next_page
    assert page_count == 1
    assert values == (date(2026, 11, 1), date(2026, 11, 3), 11, 0)
    connection.close.assert_called_once()


@pytest.mark.parametrize(
    ("start_time", "end_time", "expected_conditions", "expected_time_values"),
    [
        (
            time(9, 0),
            None,
            ["TIME(s.`datetime`) >= %s"],
            [time(9, 0)],
        ),
        (
            None,
            time(16, 0),
            ["TIME(s.`datetime`) <= %s"],
            [time(16, 0)],
        ),
        (
            time(9, 0),
            time(16, 0),
            [
                "TIME(s.`datetime`) >= %s",
                "TIME(s.`datetime`) <= %s",
            ],
            [time(9, 0), time(16, 0)],
        ),
        (
            time(12, 0),
            time(12, 0),
            [],
            [],
        ),
        (
            time(9, 0),
            time(9, 0),
            [],
            [],
        ),
    ],
)
def test_report_applies_optional_inclusive_time_of_day_filters(
    start_time: time | None,
    end_time: time | None,
    expected_conditions: list[str],
    expected_time_values: list[time],
) -> None:
    """Filtruje czas sygnału inkluzywnie, niezależnie dla każdej granicy."""
    repository = app.MarketDataRepository.__new__(app.MarketDataRepository)
    repository.database_settings = {}
    connection = Mock()
    cursor = Mock()
    connection.cursor.return_value = cursor
    cursor.fetchall.return_value = [(datetime(2026, 11, 1, 9), 1)]

    with patch("app.mysql.connector.connect", return_value=connection):
        repository.fetch_transaction_report_page(
            date(2026, 11, 1),
            date(2026, 11, 2),
            0,
            ["signal_datetime"],
            {},
            start_time=start_time,
            end_time=end_time,
        )

    query, values = cursor.execute.call_args.args
    assert all(condition in query for condition in expected_conditions)
    assert "s.`datetime` >= %s" in query
    assert "s.`datetime` < %s" in query
    if start_time is not None and start_time == end_time:
        assert "TIME(s.`datetime`)" not in query
    assert tuple(values[2:2 + len(expected_time_values)]) == tuple(
        expected_time_values
    )
    assert values[-2:] == (11, 0)
    connection.close.assert_called_once()


def test_time_filters_combine_with_dates_other_filters_and_summaries() -> None:
    """Zakres godzin współdziała z datami i filtrami w danych oraz podsumowaniu."""
    repository = app.MarketDataRepository.__new__(app.MarketDataRepository)
    repository.database_settings = {}
    connection = Mock()
    cursor = Mock()
    connection.cursor.return_value = cursor
    cursor.fetchall.return_value = [
        (datetime(2026, 11, 1, 12), Decimal("10"), 1)
    ]
    cursor.fetchone.return_value = (Decimal("10"), 1, 0)

    with patch("app.mysql.connector.connect", return_value=connection):
        repository.fetch_transaction_report_page(
            date(2026, 11, 1),
            date(2026, 11, 2),
            0,
            ["signal_datetime", "transaction_100zl_deal"],
            {"product": ["EUR/USD"]},
            start_time=time(9, 0),
            end_time=time(16, 0),
        )

    data_query, data_values = cursor.execute.call_args_list[0].args
    summary_query, summary_values = cursor.execute.call_args_list[1].args
    for query in (data_query, summary_query):
        assert "s.`datetime` >= %s" in query
        assert "s.`datetime` < %s" in query
        assert "TIME(s.`datetime`) >= %s" in query
        assert "TIME(s.`datetime`) <= %s" in query
        assert "s.product IN (%s)" in query
        assert "insert_date" not in query
    assert data_values == (
        date(2026, 11, 1),
        date(2026, 11, 3),
        time(9, 0),
        time(16, 0),
        "EUR/USD",
        11,
        0,
    )
    assert summary_values == (
        date(2026, 11, 1),
        date(2026, 11, 3),
        time(9, 0),
        time(16, 0),
        "EUR/USD",
    )
    connection.close.assert_called_once()


def test_report_refetch_after_clearing_time_filters_uses_no_stale_bounds() -> None:
    """Ponowne pobranie bez godzin usuwa poprzednie ograniczenia czasu."""
    repository = app.MarketDataRepository.__new__(app.MarketDataRepository)
    repository.database_settings = {}
    connections = [Mock(), Mock()]
    cursors = [Mock(), Mock()]
    for connection, cursor in zip(connections, cursors):
        connection.cursor.return_value = cursor
        cursor.fetchall.return_value = []

    with patch(
        "app.mysql.connector.connect", side_effect=connections
    ):
        for start_time in (time(9, 0), None):
            repository.fetch_transaction_report_page(
                date(2026, 11, 1),
                date(2026, 11, 2),
                0,
                ["signal_datetime"],
                {},
                start_time=start_time,
            )

    first_query, first_values = cursors[0].execute.call_args.args
    second_query, second_values = cursors[1].execute.call_args.args
    assert "TIME(s.`datetime`) >= %s" in first_query
    assert time(9, 0) in first_values
    assert "TIME(s.`datetime`)" not in second_query
    assert time(9, 0) not in second_values
    for connection in connections:
        connection.close.assert_called_once()


def test_report_endpoint_rejects_reversed_time_range_without_querying() -> None:
    """Zwraca walidację 422, zamiast wykonywać mylące filtrowanie."""
    repository = Mock()
    request = SimpleNamespace(
        app=SimpleNamespace(state=SimpleNamespace(repository=repository))
    )
    report = app.TransactionReportRequest(columns=["signal_datetime"])

    with pytest.raises(app.HTTPException) as exception:
        app.filtered_transaction_report(
            request,
            report,
            date(2026, 11, 1),
            date(2026, 11, 2),
            start_time=time(17, 0),
            end_time=time(9, 0),
        )

    assert exception.value.status_code == 422
    assert "Godzina początkowa" in exception.value.detail
    repository.fetch_transaction_report_page.assert_not_called()


def test_report_rejects_timezone_offsets_for_local_time_filters() -> None:
    """Nie miesza godzin polskich z wartościami zawierającymi offset UTC."""
    with pytest.raises(ValueError, match="lokalny czas"):
        app.validate_time_range(time(9, 0, tzinfo=timezone.utc), None)


def test_report_filters_by_prompt_version_with_missing_and_other_filters() -> None:
    """Filtr wersji działa na historii decyzji, razem z innymi filtrami."""
    repository = app.MarketDataRepository.__new__(app.MarketDataRepository)
    repository.database_settings = {}
    connection = Mock()
    cursor = Mock()
    connection.cursor.return_value = cursor
    cursor.fetchall.return_value = [("1.1", 1)]

    with patch("app.mysql.connector.connect", return_value=connection):
        rows, _, _, _ = repository.fetch_transaction_report_page(
            date(2026, 11, 1),
            date(2026, 11, 2),
            0,
            ["verification_prompt_version"],
            {
                "verification_prompt_version": ["1.1", "1.10", "__none__"],
                "product": ["EUR/USD"],
                "verifier_id": ["openrouter"],
            },
        )

    query, values = cursor.execute.call_args.args
    assert "LEFT JOIN verification_prompt_versions AS pv" in query
    assert "ON pv.id = ad.prompt_version_id" in query
    assert "pv.id IS NULL" in query
    assert query.count("pv.major_version = %s AND pv.minor_version = %s") == 2
    assert "t.verifier_id IN (%s)" in query
    # Wersja 1.10 ma minor=10, a nie jest mylona z 1.1.
    assert (1, 1, 1, 10) == tuple(values[2:6])
    assert "openrouter" in values and "EUR/USD" in values
    assert rows == [["1.1"]]


def test_repository_filters_ai_reasons_by_symbols_and_old_format() -> None:
    """Łączy symbole i stary format jako alternatywy bez powielania transakcji."""
    repository = app.MarketDataRepository.__new__(app.MarketDataRepository)
    repository.database_settings = {}
    connection = Mock()
    cursor = Mock()
    connection.cursor.return_value = cursor
    cursor.fetchall.side_effect = [
        [
            ("ZT02", "Struktura potwierdza kierunek"),
            ("ZP01", "Odbicie od poziomu"),
        ],
        [],
    ]

    with patch("app.mysql.connector.connect", return_value=connection):
        repository.fetch_transaction_report_page(
            date(2026, 11, 1),
            date(2026, 11, 2),
            0,
            ["ai_decision_reason_msg"],
            {
                "ai_decision_reason_msg": [
                    "ZT02",
                    "ZP01",
                    "__legacy_reason__",
                ]
            },
        )

    query, values = cursor.execute.call_args_list[1].args
    assert query.count("REGEXP_LIKE(ad.ai_decision_reason_msg, %s, 'c')") == 2
    assert "NOT REGEXP_LIKE(ad.ai_decision_reason_msg, %s, 'c')" in query
    assert "pv.minor_version >= %s" in query
    assert "pv.id IS NOT NULL" in query
    assert "pv.major_version < %s" in query
    assert "FROM verification_reason_symbols" not in query
    assert values[:2] == (date(2026, 11, 1), date(2026, 11, 3))
    assert values[2:7] == (
        1,
        1,
        3,
        "(^|[^A-Za-z0-9])(ZP01|ZT02)([^A-Za-z0-9]|$)",
        "(^|[^A-Za-z0-9])(ZP01|ZT02)([^A-Za-z0-9]|$)",
    )
    assert values[7:10] == (1, 1, 3)
    assert values[-2:] == (11, 0)
    connection.close.assert_called_once()


def test_ai_reason_filters_are_combined_with_dates_products_pages_and_summary() -> None:
    """Zastosowuje te same filtry do strony i podsumowania bez duplikatów."""
    repository = app.MarketDataRepository.__new__(app.MarketDataRepository)
    repository.database_settings = {}
    connection = Mock()
    cursor = Mock()
    connection.cursor.return_value = cursor
    cursor.fetchall.side_effect = [
        [("ZT02", "Struktura potwierdza kierunek")],
        [(datetime(2026, 11, 1, 10), Decimal("12.5"), 1)],
    ]
    cursor.fetchone.return_value = (Decimal("12.5"), 1, 0)

    with patch("app.mysql.connector.connect", return_value=connection):
        repository.fetch_transaction_report_page(
            date(2026, 11, 1),
            date(2026, 11, 2),
            0,
            ["signal_datetime", "transaction_100zl_deal"],
            {
                "product": ["EUR/USD"],
                "ai_decision_reason_msg": ["ZT02"],
            },
            start_time=time(8, 0),
            end_time=time(16, 0),
        )

    data_query, data_values = cursor.execute.call_args_list[1].args
    summary_query, summary_values = cursor.execute.call_args_list[2].args
    for query in (data_query, summary_query):
        assert "s.`datetime` >= %s" in query
        assert "s.`datetime` < %s" in query
        assert "TIME(s.`datetime`) >= %s" in query
        assert "TIME(s.`datetime`) <= %s" in query
        assert "s.product IN (%s)" in query
        assert "REGEXP_LIKE(ad.ai_decision_reason_msg, %s, 'c')" in query
        assert "COUNT(*) OVER()" in query or "SUM(t.transaction_100zl_deal)" in query
    assert data_values[:9] == (
        date(2026, 11, 1),
        date(2026, 11, 3),
        time(8, 0),
        time(16, 0),
        "EUR/USD",
        1,
        1,
        3,
        "(^|[^A-Za-z0-9])(ZT02)([^A-Za-z0-9]|$)",
    )
    assert data_values[-2:] == (11, 0)
    assert summary_values[:9] == data_values[:9]
    assert len(data_values) == len(summary_values) + 2
    connection.close.assert_called_once()


def test_repository_rejects_ai_reason_symbol_missing_from_database_catalog() -> None:
    """Nie pozwala filtrować po kodzie spoza dynamicznego słownika bazy."""
    repository = app.MarketDataRepository.__new__(app.MarketDataRepository)
    repository.database_settings = {}
    connection = Mock()
    cursor = Mock()
    connection.cursor.return_value = cursor
    cursor.fetchall.return_value = [("ZT02", "Opis")]

    with patch("app.mysql.connector.connect", return_value=connection):
        with pytest.raises(ValueError, match="verification_reason_symbols"):
            repository.fetch_transaction_report_page(
                date(2026, 11, 1),
                date(2026, 11, 2),
                0,
                ["ai_decision_reason_msg"],
                {"ai_decision_reason_msg": ["UNLISTED"]},
            )

    assert cursor.execute.call_count == 1
    connection.close.assert_called_once()


@pytest.mark.parametrize(
    ("reason", "version", "expected"),
    [
        (
            "ZT02 - Struktura potwierdza kierunek; ZP01 - Odbicie",
            (1, 3),
            "ZT02, ZP01",
        ),
        (
            "Długi historyczny opis uzasadnienia.",
            (1, 2),
            "Długi historyczny opis uzasadnienia.",
        ),
        (
            "Mieszany tekst ZT02 oraz dodatkowe zdanie.",
            (1, 3),
            "ZT02",
        ),
        (
            "ZT02 - Struktura potwierdza kierunek",
            (1, 2),
            "ZT02 - Struktura potwierdza kierunek",
        ),
        (
            "ZT02 - opis bez wersji promptu",
            None,
            "ZT02 - opis bez wersji promptu",
        ),
        ("XZT02 oraz ZP01X", (1, 3), "XZT02 oraz ZP01X"),
    ],
)
def test_report_displays_catalog_symbols_only_for_symbolic_prompt_versions(
    reason: str, version: tuple[int, int] | None, expected: str
) -> None:
    """Wyświetla rozpoznane kody dla promptu 1.3 i pozostawia resztę tekstu."""
    assert app._format_transaction_report_cell(
        "ai_decision_reason_msg",
        reason,
        reason_symbols={"ZT02", "ZP01"},
        prompt_version=version,
    ) == expected


@pytest.mark.parametrize(
    ("reason", "version", "expected"),
    [
        (
            "ZT02 - Struktura potwierdza kierunek; ZP01 - Odbicie",
            (1, 3),
            "ZT02, ZP01",
        ),
        ("Stary tekst historyczny bez symboli.", (1, 2), "Stary tekst historyczny bez symboli."),
    ],
)
def test_report_page_displays_symbols_and_keeps_legacy_reason_text(
    reason: str, version: tuple[int, int], expected: str
) -> None:
    """Sprawdza format w rzeczywistym wierszu raportu, nie tylko helper."""
    repository = app.MarketDataRepository.__new__(app.MarketDataRepository)
    repository.database_settings = {}
    connection = Mock()
    cursor = Mock()
    connection.cursor.return_value = cursor
    cursor.fetchall.side_effect = [
        [
            ("ZT02", "Struktura potwierdza kierunek"),
            ("ZP01", "Odbicie od poziomu"),
        ],
        [(reason, *version, 1)],
    ]

    with patch("app.mysql.connector.connect", return_value=connection):
        rows, _, _, _ = repository.fetch_transaction_report_page(
            date(2026, 11, 1),
            date(2026, 11, 2),
            0,
            ["ai_decision_reason_msg"],
            {},
        )

    query = cursor.execute.call_args_list[1].args[0]
    assert "pv.major_version, pv.minor_version" in query
    assert rows == [[expected]]
    connection.close.assert_called_once()


def test_report_rejects_invalid_prompt_version_filter_values() -> None:
    """Do SQL trafiają tylko poprawne wersje liczbowe lub brak wersji."""
    repository = app.MarketDataRepository.__new__(app.MarketDataRepository)
    repository.database_settings = {}

    with pytest.raises(ValueError, match="verification_prompt_version"):
        repository.fetch_transaction_report_page(
            date(2026, 11, 1),
            date(2026, 11, 2),
            0,
            ["verification_prompt_version"],
            {"verification_prompt_version": ["1.x"]},
        )


def test_repository_summarizes_profitability_with_value_columns() -> None:
    """Udostępnia skuteczność przy kolumnach wartości, bez kolumn statusu."""
    repository = app.MarketDataRepository.__new__(app.MarketDataRepository)
    repository.database_settings = {}
    connection = Mock()
    cursor = Mock()
    connection.cursor.return_value = cursor
    cursor.fetchall.return_value = [(1, 2, 1)]
    cursor.fetchone.return_value = (123, 456, 2, 1, 1, 3)

    with patch("app.mysql.connector.connect", return_value=connection):
        rows, summary, has_next_page, page_count = (
            repository.fetch_transaction_report_page(
                date(2026, 11, 1),
                date(2026, 11, 2),
                0,
                ["deal_20", "transaction_100zl_deal"],
                {},
            )
        )

    summary_query = cursor.execute.call_args_list[1].args[0]
    assert "COUNT(DISTINCT CASE" in summary_query
    assert "p.`100zl_deal_20` > 0 THEN s.id END" in summary_query
    assert "t.transaction_100zl_deal > 0 THEN 1 ELSE 0 END" in summary_query
    assert rows == [["1", "2"]]
    assert summary == [
        "Suma: 123",
        "Suma: 456",
        "+66.67% / -33.33%",
        "+25.00% / -75.00%",
        "",
    ]
    assert not has_next_page
    assert page_count == 1
    connection.close.assert_called_once()


def test_repository_summarizes_signal_profitability_for_each_window() -> None:
    """Liczy osobny procent dodatnich sygnałów dla okien 20 i 60 minut."""
    repository = app.MarketDataRepository.__new__(app.MarketDataRepository)
    repository.database_settings = {}
    connection = Mock()
    cursor = Mock()
    connection.cursor.return_value = cursor
    cursor.fetchall.return_value = [(10, 20, 1)]
    cursor.fetchone.return_value = (100, 200, 2, 1, 1, 2)

    with patch("app.mysql.connector.connect", return_value=connection):
        rows, summary, has_next_page, page_count = (
            repository.fetch_transaction_report_page(
                date(2026, 11, 1),
                date(2026, 11, 2),
                0,
                ["deal_20", "deal_60"],
                {},
            )
        )

    summary_query = cursor.execute.call_args_list[1].args[0]
    assert "p.`100zl_deal_20` > 0 THEN s.id END" in summary_query
    assert "p.`100zl_deal_20` < 0 THEN s.id END" in summary_query
    assert "p.`100zl_deal_60` > 0 THEN s.id END" in summary_query
    assert "p.`100zl_deal_60` < 0 THEN s.id END" in summary_query
    assert rows == [["10", "20"]]
    assert summary == [
        "Suma: 100",
        "Suma: 200",
        "+66.67% / -33.33%",
        "",
        "+33.33% / -66.67%",
    ]
    assert not has_next_page
    assert page_count == 1
    connection.close.assert_called_once()


def test_status_columns_do_not_request_percentages_without_value_columns() -> None:
    """Nie liczy podsumowań statusu, gdy wybrano wyłącznie kolumny statusu."""
    repository = app.MarketDataRepository.__new__(app.MarketDataRepository)
    repository.database_settings = {}
    connection = Mock()
    cursor = Mock()
    connection.cursor.return_value = cursor
    cursor.fetchall.return_value = [("long", "closed", 1)]

    with patch("app.mysql.connector.connect", return_value=connection):
        rows, summary, has_next_page, page_count = (
            repository.fetch_transaction_report_page(
                date(2026, 11, 1),
                date(2026, 11, 2),
                0,
                ["signal_status", "transaction_status"],
                {},
            )
        )

    assert rows == [["long", "closed"]]
    assert summary == ["", "", "", "", ""]
    assert len(cursor.execute.call_args_list) == 1
    assert not has_next_page
    assert page_count == 1
    connection.close.assert_called_once()


def test_average_percentage_is_counted_separately_for_both_intervals() -> None:
    """Procent ŚREDNIO bierze znak średniego salda, a MAX zostaje bez zmian."""
    repository = app.MarketDataRepository.__new__(app.MarketDataRepository)
    repository.database_settings = {}
    connection = Mock()
    cursor = Mock()
    connection.cursor.return_value = cursor
    cursor.fetchall.return_value = [("1", "2", "3", "4", 1)]
    cursor.fetchone.return_value = (
        Decimal("10"), Decimal("1"), Decimal("20"), Decimal("2"),
        3, 1, 1, 3,
        Decimal("5"), Decimal("6"),
        2, 1,
        0, 0,
    )

    with patch("app.mysql.connector.connect", return_value=connection):
        _rows, summary, _next, _pages = repository.fetch_transaction_report_page(
            date(2026, 11, 1),
            date(2026, 11, 2),
            0,
            [
                "deal_20",
                "average_saldo_20_minutes_100zl",
                "deal_60",
                "average_saldo_60_minutes_100zl",
            ],
            {},
        )

    summary_query = cursor.execute.call_args_list[1].args[0]
    assert "p.average_saldo_20_minutes > 0 THEN s.id END" in summary_query
    assert "p.average_saldo_20_minutes < 0 THEN s.id END" in summary_query
    assert "p.average_saldo_60_minutes > 0 THEN s.id END" in summary_query
    assert "p.average_saldo_60_minutes < 0 THEN s.id END" in summary_query
    assert "p.`100zl_deal_20` > 0 THEN s.id END" in summary_query
    assert summary[4] == "+75.00% / -25.00%"
    assert summary[6] == "+25.00% / -75.00%"
    assert summary[9] == "+66.67% / -33.33%"
    assert summary[10] == "-"


def test_average_percentage_uses_all_filtered_rows_not_only_current_page() -> None:
    """Podsumowanie nie ma LIMIT/OFFSET i używa tych samych filtrów co tabela."""
    repository = app.MarketDataRepository.__new__(app.MarketDataRepository)
    repository.database_settings = {}
    connection = Mock()
    cursor = Mock()
    connection.cursor.return_value = cursor
    cursor.fetchall.return_value = [("EUR/USD", Decimal("1"), 25)] * 11
    cursor.fetchone.return_value = (Decimal("3"), Decimal("1"), 5, 0)

    with patch("app.mysql.connector.connect", return_value=connection):
        _rows, summary, has_next_page, page_count = (
            repository.fetch_transaction_report_page(
                date(2026, 11, 1),
                date(2026, 11, 2),
                1,
                ["product", "average_saldo_20_minutes_100zl"],
                {"product": ["EUR/USD"]},
            )
        )

    data_query, data_values = cursor.execute.call_args_list[0].args
    summary_query, summary_values = cursor.execute.call_args_list[1].args
    assert "s.product IN (%s)" in summary_query
    assert "LIMIT" not in summary_query
    assert summary_values == data_values[:-2]
    assert summary[-1] == "+100.00% / -0.00%"


def test_repository_filters_transactions_and_summarizes_all_matches() -> None:
    """Używa zakresu dat i filtrów parametryzowanych, a podsumowanie liczy dla całości."""
    repository = app.MarketDataRepository.__new__(app.MarketDataRepository)
    repository.database_settings = {}
    connection = Mock()
    cursor = Mock()
    connection.cursor.return_value = cursor
    cursor.fetchall.return_value = [
        ("EUR/USD", Decimal("1.25"), Decimal("10.00"), 11)
        for _ in range(11)
    ]
    cursor.fetchone.return_value = (
        Decimal("1.10"),
        Decimal("100.00"),
        2,
        1,
    )

    with patch("app.mysql.connector.connect", return_value=connection):
        rows, summary, has_next_page, page_count = (
            repository.fetch_transaction_report_page(
                date(2026, 11, 1),
                date(2026, 11, 2),
                0,
                ["product", "saldo_20_aggr_candles", "deal_20"],
                {
                    "product": ["EUR/USD"],
                    "deal_20": ["positive"],
                },
            )
        )

    assert len(rows) == 10
    assert rows[0] == ["EUR/USD", "1.25", "10.00"]
    assert summary == [
        "",
        "Średnia: 1.10",
        "Suma: 100.00",
        "+66.67% / -33.33%",
        "",
        "",
    ]
    assert has_next_page
    assert page_count == 2
    data_query, data_values = cursor.execute.call_args_list[0].args
    assert "JOIN signal_potention AS p" in data_query
    assert "s.product IN (%s)" in data_query
    assert "p.`100zl_deal_20` >= 0" in data_query
    assert "LIMIT %s OFFSET %s" in data_query
    assert data_values == (
        date(2026, 11, 1),
        date(2026, 11, 3),
        "EUR/USD",
        11,
        0,
    )
    assert cursor.execute.call_args_list[1].args[1] == data_values[:-2]
    connection.close.assert_called_once()


def test_report_returns_unified_spread_and_averages_selected_source() -> None:
    """Pokazuje spread transakcji i dołącza źródło dla podpowiedzi UI."""
    repository = app.MarketDataRepository.__new__(app.MarketDataRepository)
    repository.database_settings = {}
    connection = Mock()
    cursor = Mock()
    connection.cursor.return_value = cursor
    cursor.fetchall.return_value = [
        (Decimal("0.00200"), "transactions", 1)
    ]
    cursor.fetchone.return_value = (Decimal("0.00300"),)

    with patch("app.mysql.connector.connect", return_value=connection):
        rows, summary, has_next_page, page_count = (
            repository.fetch_transaction_report_page(
                date(2026, 11, 1),
                date(2026, 11, 2),
                0,
                ["spread"],
                {},
            )
        )

    data_query, data_values = cursor.execute.call_args_list[0].args
    summary_query, summary_values = cursor.execute.call_args_list[1].args
    assert "COALESCE(t.true_spread, p.average_spread)" in data_query
    assert "THEN 'transactions'" in data_query
    assert "THEN 'signal_potential'" in data_query
    assert "AVG(COALESCE(t.true_spread, p.average_spread))" in summary_query
    assert data_values == (date(2026, 11, 1), date(2026, 11, 3), 11, 0)
    assert summary_values == data_values[:-2]
    assert rows == [["0.00200", "transactions"]]
    assert summary == ["Średnia: 0.00300", "", "", ""]
    assert not has_next_page
    assert page_count == 1
    connection.close.assert_called_once()


@pytest.mark.parametrize(
    ("transaction_spread", "potential_spread", "resolved", "source"),
    [
        (Decimal("0.10"), Decimal("0.20"), Decimal("0.10"), "transactions"),
        (Decimal("0.10"), None, Decimal("0.10"), "transactions"),
        (None, Decimal("0.20"), Decimal("0.20"), "signal_potential"),
        (None, None, None, "missing"),
        (Decimal("0.30"), Decimal("0.20"), Decimal("0.30"), "transactions"),
        (Decimal("0"), Decimal("0.20"), Decimal("0"), "transactions"),
        (None, Decimal("0"), Decimal("0"), "signal_potential"),
    ],
)
def test_report_spread_source_handles_null_zero_and_priority(
    transaction_spread: Decimal | None,
    potential_spread: Decimal | None,
    resolved: Decimal | None,
    source: str,
) -> None:
    """Zachowuje priorytet źródeł i nie utożsamia zera z NULL."""
    sql_connection = sqlite3.connect(":memory:")
    try:
        sql_cursor = sql_connection.cursor()
        sql_cursor.execute(
            f"""
            SELECT
                {app.TRANSACTION_PAGE_COLUMNS["spread"]["expression"]},
                {app.TRANSACTION_SPREAD_SOURCE_EXPRESSION}
            FROM (SELECT ? AS true_spread) AS t
            CROSS JOIN (SELECT ? AS average_spread) AS p
            """,
            (
                None if transaction_spread is None else str(transaction_spread),
                None if potential_spread is None else str(potential_spread),
            ),
        )
        database_value, database_source = sql_cursor.fetchone()
    finally:
        sql_connection.close()
    database_value = (
        None if database_value is None else Decimal(str(database_value))
    )
    assert database_value == resolved
    assert database_source == source

    repository = app.MarketDataRepository.__new__(app.MarketDataRepository)
    repository.database_settings = {}
    connection = Mock()
    cursor = Mock()
    connection.cursor.return_value = cursor
    cursor.fetchall.return_value = [(database_value, database_source, 1)]
    cursor.fetchone.return_value = (database_value,)

    with patch("app.mysql.connector.connect", return_value=connection):
        rows, _summary, _has_next_page, _page_count = (
            repository.fetch_transaction_report_page(
                date(2026, 11, 1),
                date(2026, 11, 2),
                0,
                ["spread"],
                {},
            )
        )

    data_query = cursor.execute.call_args_list[0].args[0]
    assert "COALESCE(t.true_spread, p.average_spread)" in data_query
    assert "LEFT JOIN signal_potention AS p ON p.signal_id = s.id" in data_query
    assert rows == [
        ["" if database_value is None else str(database_value), database_source]
    ]


def test_report_spread_filter_uses_fallback_and_keeps_stable_pagination() -> None:
    """Filtruje po wartości końcowej i zachowuje kolejność oraz paginację."""
    repository = app.MarketDataRepository.__new__(app.MarketDataRepository)
    repository.database_settings = {}
    connection = Mock()
    cursor = Mock()
    connection.cursor.return_value = cursor
    cursor.fetchall.return_value = [
        (Decimal("0.20"), "signal_potential", 21)
    ] * 11
    cursor.fetchone.return_value = (Decimal("0.20"),)

    with patch("app.mysql.connector.connect", return_value=connection):
        rows, _summary, has_next_page, page_count = (
            repository.fetch_transaction_report_page(
                date(2026, 11, 1),
                date(2026, 11, 2),
                1,
                ["spread"],
                {"spread": ["0.20"]},
            )
        )

    data_query, data_values = cursor.execute.call_args_list[0].args
    assert "COALESCE(t.true_spread, p.average_spread) IN (%s)" in data_query
    assert "ORDER BY s.`datetime` DESC, s.id DESC, t.id DESC" in data_query
    assert "LIMIT %s OFFSET %s" in data_query
    assert data_values == (
        date(2026, 11, 1),
        date(2026, 11, 3),
        "0.20",
        11,
        10,
    )
    assert len(cursor.execute.call_args_list) == 2
    assert rows == [["0.20", "signal_potential"]] * 10
    assert has_next_page
    assert page_count == 3


def test_report_averages_new_windows_and_sums_selected_candle_balance() -> None:
    """Podsumowuje średnie salda średnią, a saldo wybranej świecy sumą."""
    repository = app.MarketDataRepository.__new__(app.MarketDataRepository)
    repository.database_settings = {}
    connection = Mock()
    cursor = Mock()
    connection.cursor.return_value = cursor
    cursor.fetchall.return_value = [
        (Decimal("0.00100"), Decimal("0.00200"), Decimal("-0.00030"), 1)
    ]
    cursor.fetchone.return_value = (
        Decimal("0.00110"),
        Decimal("0.00210"),
        Decimal("-0.00030"),
    )

    with patch("app.mysql.connector.connect", return_value=connection):
        rows, summary, has_next_page, page_count = (
            repository.fetch_transaction_report_page(
                date(2026, 11, 1),
                date(2026, 11, 2),
                0,
                [
                    "average_saldo_20_minutes",
                    "average_saldo_60_minutes",
                    "selected_candle_balance",
                ],
                {},
                15,
            )
        )

    data_query = cursor.execute.call_args_list[0].args[0]
    summary_query = cursor.execute.call_args_list[1].args[0]
    assert "p.average_saldo_20_minutes" in data_query
    assert "p.average_saldo_60_minutes" in data_query
    assert "p.`saldo15can`" in data_query
    assert "AVG(p.average_saldo_20_minutes)" in summary_query
    assert "AVG(p.average_saldo_60_minutes)" in summary_query
    assert "SUM(p.`saldo15can`)" in summary_query
    assert rows == [["0.00100", "0.00200", "-0.00030"]]
    assert summary == [
        "Średnia: 0.00110",
        "Średnia: 0.00210",
        "Suma: -0.00030",
        "",
        "",
        "",
    ]
    assert not has_next_page
    assert page_count == 1
    connection.close.assert_called_once()


def test_report_converts_average_balances_and_summarizes_all_filtered_rows() -> None:
    """Przelicza średnie salda na 100 zł i liczy obie agregacje."""
    repository = app.MarketDataRepository.__new__(app.MarketDataRepository)
    repository.database_settings = {}
    connection = Mock()
    cursor = Mock()
    connection.cursor.return_value = cursor
    cursor.fetchall.return_value = [
        (Decimal("1.25000"), Decimal("2.50000"), 4),
        (Decimal("-1.25000"), Decimal("-2.50000"), 4),
        (Decimal("0.00000"), Decimal("0.00000"), 4),
        (None, None, 4),
    ]
    cursor.fetchone.return_value = (
        Decimal("0.00000"),
        Decimal("0.00000"),
        Decimal("0.00000"),
        Decimal("0.00000"),
        1,
        1,
        0,
        0,
    )

    with patch("app.mysql.connector.connect", return_value=connection):
        rows, summary, has_next_page, page_count = (
            repository.fetch_transaction_report_page(
                date(2026, 11, 1),
                date(2026, 11, 2),
                0,
                [
                    "average_saldo_20_minutes_100zl",
                    "average_saldo_60_minutes_100zl",
                ],
                {"product": ["EUR/USD"]},
            )
        )

    data_query, data_values = cursor.execute.call_args_list[0].args
    summary_query, summary_values = cursor.execute.call_args_list[1].args
    expected_value_expression_20 = (
        "TRUNCATE(100 * 30 * p.average_saldo_20_minutes "
        "/ NULLIF(s.price, 0), 5)"
    )
    expected_value_expression_60 = (
        "TRUNCATE(100 * 30 * p.average_saldo_60_minutes "
        "/ NULLIF(s.price, 0), 5)"
    )
    assert expected_value_expression_20 in data_query
    assert expected_value_expression_60 in data_query
    assert f"AVG({expected_value_expression_20})" in summary_query
    assert f"AVG({expected_value_expression_60})" in summary_query
    assert f"SUM({expected_value_expression_20})" in summary_query
    assert f"SUM({expected_value_expression_60})" in summary_query
    assert "LIMIT %s OFFSET %s" not in summary_query
    assert summary_values == data_values[:-2]
    assert rows == [
        ["1.25000", "2.50000"],
        ["-1.25000", "-2.50000"],
        ["0.00000", "0.00000"],
        ["-", "-"],
    ]
    assert summary == [
        "Średnia: 0.00000",
        "Średnia: 0.00000",
        "",
        "",
        "",
        "Suma: 0.00000",
        "Suma: 0.00000",
        "+50.00% / -50.00%",
        "-",
    ]
    assert not has_next_page
    assert page_count == 1
    connection.close.assert_called_once()


@pytest.mark.parametrize(
    "positive, negative, expected",
    [
        (2, 1, "+66.67% / -33.33%"),
        (5, 0, "+100.00% / -0.00%"),
        (0, 4, "+0.00% / -100.00%"),
        (0, 0, "-"),
    ],
)
def test_positive_percentage_formula(positive, negative, expected) -> None:
    """Wzór pomija zera i NULL (nie wchodzą do liczników) oraz daje '-' bez danych."""
    assert app._format_positive_signal_percentage(positive, negative) == expected


def test_report_shows_dash_when_no_average_balance_values_are_available() -> None:
    """Pokazuje kreskę w wierszu i podsumowaniu, gdy brak wyliczonych sald."""
    repository = app.MarketDataRepository.__new__(app.MarketDataRepository)
    repository.database_settings = {}
    connection = Mock()
    cursor = Mock()
    connection.cursor.return_value = cursor
    cursor.fetchall.return_value = [(None, 1)]
    cursor.fetchone.return_value = (None, None, 0, 0)

    with patch("app.mysql.connector.connect", return_value=connection):
        rows, summary, _, _ = repository.fetch_transaction_report_page(
            date(2026, 11, 1),
            date(2026, 11, 2),
            0,
            ["average_saldo_20_minutes_100zl"],
            {},
        )

    assert rows == [["-"]]
    assert summary == ["Średnia: -", "", "", "", "Suma: -", "-"]


def test_report_rejects_missing_or_out_of_range_candle_minute() -> None:
    """Nie interpoluje numeru świecy, zanim nie zweryfikuje zakresu 1–60."""
    repository = app.MarketDataRepository.__new__(app.MarketDataRepository)
    repository.database_settings = {}

    for selected_minute in (None, 0, 61):
        with pytest.raises(ValueError):
            repository.fetch_transaction_report_page(
                date(2026, 11, 1),
                date(2026, 11, 2),
                0,
                ["selected_candle_balance"],
                {},
                selected_minute,
            )


def test_repository_uses_minute_and_ai_point_ranges_as_filters() -> None:
    """Zamienia przedziały czasu i punktów AI na granice SQL."""
    repository = app.MarketDataRepository.__new__(app.MarketDataRepository)
    repository.database_settings = {}
    connection = Mock()
    cursor = Mock()
    connection.cursor.return_value = cursor
    cursor.fetchall.return_value = []
    cursor.fetchone.return_value = (None, None)

    with patch("app.mysql.connector.connect", return_value=connection):
        rows, summary, has_next_page, page_count = (
            repository.fetch_transaction_report_page(
                date(2026, 11, 1),
                date(2026, 11, 2),
                0,
                ["time_to_open", "ai_pts"],
                {
                    "time_to_open": ["0", "1-5", "21+"],
                    "ai_pts": ["81-100"],
                },
            )
        )

    query, values = cursor.execute.call_args_list[0].args
    assert "t.time_to_open = %s" in query
    assert "t.time_to_open BETWEEN %s AND %s" in query
    assert "t.time_to_open >= %s" in query
    assert "ad.ai_pts BETWEEN %s AND %s" in query
    assert values == (
        date(2026, 11, 1),
        date(2026, 11, 3),
        0,
        1,
        5,
        21,
        81,
        100,
        11,
        0,
    )
    assert rows == []
    assert summary == ["", "", "", "", ""]
    assert not has_next_page
    assert page_count == 1


@pytest.mark.parametrize(
    ("selected_era", "expected_condition"),
    [
        ("legacy", "s.id <= %s"),
        ("new", "s.id > %s"),
        ("ibkr", "(s.id > %s AND s.candle_source = 'IBKR')"),
    ],
)
def test_repository_filters_signal_era_independently_of_report_columns(
    selected_era: str, expected_condition: str
) -> None:
    """Filtruje sygnały po stałej granicy niezależnie od widocznych kolumn."""
    repository = app.MarketDataRepository.__new__(app.MarketDataRepository)
    repository.database_settings = {}
    connection = Mock()
    cursor = Mock()
    connection.cursor.return_value = cursor
    cursor.fetchall.return_value = []

    with patch("app.mysql.connector.connect", return_value=connection):
        repository.fetch_transaction_report_page(
            date(2026, 11, 1),
            date(2026, 11, 2),
            0,
            ["signal_datetime"],
            {"signal_era": [selected_era]},
        )

    query, values = cursor.execute.call_args.args
    assert expected_condition in query
    assert values == (
        date(2026, 11, 1),
        date(2026, 11, 3),
        app.LEGACY_SIGNAL_MAX_ID,
        11,
        0,
    )


def test_repository_filters_old_dax40_by_product_and_signal_id() -> None:
    """Ogranicza stare sygnały DAX 40 do instrumentu i historycznego ID."""
    repository = app.MarketDataRepository.__new__(app.MarketDataRepository)
    repository.database_settings = {}
    connection = Mock()
    cursor = Mock()
    connection.cursor.return_value = cursor
    cursor.fetchall.return_value = []

    with patch("app.mysql.connector.connect", return_value=connection):
        repository.fetch_transaction_report_page(
            date(2026, 11, 1),
            date(2026, 11, 2),
            0,
            ["signal_datetime"],
            {"signal_era": ["old_dax40"]},
        )

    query, values = cursor.execute.call_args.args
    assert "(s.product IN (%s) AND s.id <= %s)" in query
    assert values == (
        date(2026, 11, 1),
        date(2026, 11, 3),
        *app.DAX40_SIGNAL_PRODUCT_NAMES,
        app.LEGACY_DAX40_SIGNAL_MAX_ID,
        11,
        0,
    )


def test_repository_combines_old_dax40_with_other_signal_eras() -> None:
    """Łączy zaznaczone ery jako alternatywy, pozostawiając inne filtry aktywne."""
    repository = app.MarketDataRepository.__new__(app.MarketDataRepository)
    repository.database_settings = {}
    connection = Mock()
    cursor = Mock()
    connection.cursor.return_value = cursor
    cursor.fetchall.return_value = []

    with patch("app.mysql.connector.connect", return_value=connection):
        repository.fetch_transaction_report_page(
            date(2026, 11, 1),
            date(2026, 11, 2),
            0,
            ["signal_datetime"],
            {"signal_era": ["new", "old_dax40"]},
        )

    query, values = cursor.execute.call_args.args
    assert "(s.id > %s OR (s.product IN (%s) AND s.id <= %s))" in query
    assert values == (
        date(2026, 11, 1),
        date(2026, 11, 3),
        app.LEGACY_SIGNAL_MAX_ID,
        *app.DAX40_SIGNAL_PRODUCT_NAMES,
        app.LEGACY_DAX40_SIGNAL_MAX_ID,
        11,
        0,
    )


@pytest.mark.parametrize(
    ("selected_eras", "expected_condition", "boundary_count"),
    [
        (["ctrader"], "(s.candle_source = 'CTRADER')", 0),
        (["ibkr", "ctrader"], "(s.id > %s)", 1),
        (["ctrader", "legacy"], "(s.candle_source = 'CTRADER' OR s.id <= %s)", 1),
    ],
)
def test_signal_era_distinguishes_candle_brokers(
    selected_eras: list[str], expected_condition: str, boundary_count: int
) -> None:
    """IBKR i cTrader rozróżnia broker świec zapisany przy sygnale."""
    repository = app.MarketDataRepository.__new__(app.MarketDataRepository)
    repository.database_settings = {}
    connection = Mock()
    cursor = Mock()
    connection.cursor.return_value = cursor
    cursor.fetchall.return_value = []

    with patch("app.mysql.connector.connect", return_value=connection):
        repository.fetch_transaction_report_page(
            date(2026, 11, 1),
            date(2026, 11, 2),
            0,
            ["signal_datetime"],
            {"signal_era": selected_eras},
        )

    query, values = cursor.execute.call_args.args
    assert expected_condition in query
    assert values.count(app.LEGACY_SIGNAL_MAX_ID) == boundary_count


def test_repository_refreshes_dynamic_filter_values_from_database() -> None:
    """Pobiera tylko opcje używane przez listy wielokrotnego wyboru."""
    repository = app.MarketDataRepository.__new__(app.MarketDataRepository)
    repository.database_settings = {}
    connection = Mock()
    cursor = Mock()
    connection.cursor.return_value = cursor
    cursor.fetchall.side_effect = [
        [("EUR/USD",)],
        [
            ("Grok 45", "EUR/USD"),
            ("Claude Sonnet", "USD/JPY"),
            ("Legacy Algorithm", None),
        ],
        [("Verifier",)],
        [(1, 0), (1, 10), (1, 9)],
        [("groq",)],
        [("ZT02", "Struktura potwierdza kierunek")],
    ]

    with patch("app.mysql.connector.connect", return_value=connection):
        options = repository.fetch_transaction_report_options()

    assert options == {
        "product": [("EUR/USD", "EUR/USD")],
        "algorithm_name": [
            ("Grok 45", "Grok 45"),
            ("Claude Sonnet", "Claude Sonnet"),
            ("Legacy Algorithm", "Legacy Algorithm"),
        ],
        "algorithm_name_for_product:EUR/USD": [("Grok 45", "Grok 45")],
        "algorithm_name_for_product:USD/JPY": [
            ("Claude Sonnet", "Claude Sonnet")
        ],
        "ai_name": [("Verifier", "Verifier")],
        "verification_prompt_version": [
            ("1.0", "1.0"),
            ("1.10", "1.10"),
            ("1.9", "1.9"),
        ],
        "verifier_id": [("groq", "groq")],
        "ai_decision_reason_msg": [
            ("ZT02", "Struktura potwierdza kierunek")
        ],
    }
    assert len(cursor.execute.call_args_list) == 6
    assert all(
        "SELECT DISTINCT" in call.args[0]
        for call in cursor.execute.call_args_list[:3]
    )
    assert "SELECT DISTINCT s.algorithm_name, s.product" in (
        cursor.execute.call_args_list[1].args[0]
    )
    assert "JOIN `transactions` AS t ON t.signal_id = s.id" in (
        cursor.execute.call_args_list[1].args[0]
    )
    assert (
        "FROM verification_reason_symbols"
        in cursor.execute.call_args_list[5].args[0]
    )
    connection.close.assert_called_once()


def test_report_endpoint_returns_encoded_rows_summary_and_pagination() -> None:
    """Zwraca wybrane kolumny oraz wiersz podsumowania jako bezpieczny TSV."""
    repository = Mock()
    repository.fetch_transaction_report_page.return_value = (
        [["EUR/USD", "123.4"]],
        ["", "Suma: 246.8", "", "", ""],
        True,
        4,
    )
    request = SimpleNamespace(
        app=SimpleNamespace(state=SimpleNamespace(repository=repository))
    )
    report = app.TransactionReportRequest(
        columns=["product", "transaction_100zl_deal"],
        filters={"product": ["EUR/USD"]},
    )

    response = app.filtered_transaction_report(
        request, report, date(2026, 11, 1), date(2026, 11, 2), page=3
    )

    assert response.media_type.startswith("text/tab-separated-values")
    assert response.body.decode() == (
        "1\n4\n1\nEUR%2FUSD\t123.4\n\tSuma%3A%20246.8\t\t\t"
    )
    repository.fetch_transaction_report_page.assert_called_once_with(
        date(2026, 11, 1),
        date(2026, 11, 2),
        3,
        ["product", "transaction_100zl_deal"],
        {"product": ["EUR/USD"]},
        None,
        include_pending_results=False,
        variant="original",
    )


def test_report_endpoint_passes_optional_time_filters_to_repository() -> None:
    """Przekazuje obie wybrane godziny do zapytania strony raportu."""
    repository = Mock()
    repository.fetch_transaction_report_page.return_value = ([], [], False, 1)
    request = SimpleNamespace(
        app=SimpleNamespace(state=SimpleNamespace(repository=repository))
    )
    report = app.TransactionReportRequest(columns=["signal_datetime"])

    response = app.filtered_transaction_report(
        request,
        report,
        date(2026, 11, 1),
        date(2026, 11, 2),
        page=0,
        start_time=time(9, 0),
        end_time=time(16, 0),
    )

    assert response.status_code == 200
    repository.fetch_transaction_report_page.assert_called_once_with(
        date(2026, 11, 1),
        date(2026, 11, 2),
        0,
        ["signal_datetime"],
        {},
        None,
        include_pending_results=False,
        variant="original",
        start_time=time(9, 0),
        end_time=time(16, 0),
    )


def test_report_endpoint_accepts_signal_era_without_a_display_column() -> None:
    """Pozwala filtrować legacy bez dodawania go do widocznych kolumn."""
    repository = Mock()
    repository.fetch_transaction_report_page.return_value = ([], [], False, 1)
    request = SimpleNamespace(
        app=SimpleNamespace(state=SimpleNamespace(repository=repository))
    )
    report = app.TransactionReportRequest(
        columns=["signal_datetime"],
        filters={"signal_era": ["legacy"]},
    )

    response = app.filtered_transaction_report(
        request, report, date(2026, 11, 1), date(2026, 11, 2), page=0
    )

    assert response.status_code == 200
    repository.fetch_transaction_report_page.assert_called_once_with(
        date(2026, 11, 1),
        date(2026, 11, 2),
        0,
        ["signal_datetime"],
        {"signal_era": ["legacy"]},
        None,
        include_pending_results=False,
        variant="original",
    )


@pytest.mark.parametrize(
    "additional_columns",
    [
        [],
        ["average_saldo_20_minutes"],
        ["average_saldo_60_minutes"],
        ["average_saldo_20_minutes", "average_saldo_60_minutes"],
        ["average_saldo_20_minutes", "spread"],
        ["average_saldo_60_minutes", "spread"],
    ],
)
def test_report_endpoint_accepts_average_balance_column_combinations(
    additional_columns: list[str],
) -> None:
    """Akceptuje oba salda niezależnie, łącznie i z innymi kolumnami."""
    repository = Mock()
    repository.fetch_transaction_report_page.return_value = ([], [], False, 1)
    request = SimpleNamespace(
        app=SimpleNamespace(state=SimpleNamespace(repository=repository))
    )
    columns = [
        "signal_datetime",
        "product",
        "signal_status",
        "deal_20",
        "ai_name",
        "mode",
        "ai_decision",
        "transaction_100zl_deal",
        *additional_columns,
    ]
    report = app.TransactionReportRequest(columns=columns)

    response = app.filtered_transaction_report(
        request, report, date(2026, 11, 1), date(2026, 11, 2), page=0
    )

    assert response.status_code == 200
    repository.fetch_transaction_report_page.assert_called_once_with(
        date(2026, 11, 1),
        date(2026, 11, 2),
        0,
        columns,
        {},
        None,
        include_pending_results=False,
        variant="original",
    )


def test_transaction_page_exposes_one_spread_key_and_rejects_old_keys() -> None:
    """Tabela używa jednego klucza Spread, nie starych dwóch kolumn."""
    assert "spread" in app.TRANSACTION_PAGE_COLUMNS
    assert "average_spread" not in app.TRANSACTION_PAGE_COLUMNS
    assert "true_spread" not in app.TRANSACTION_PAGE_COLUMNS
    assert "average_spread" in app.TRANSACTION_REPORT_COLUMNS
    assert "true_spread" in app.TRANSACTION_REPORT_COLUMNS


def test_filtered_report_transmits_spread_source_as_hidden_metadata() -> None:
    """Dołącza źródło do protokołu, nie tworząc widocznej kolumny."""
    repository = Mock()
    repository.fetch_transaction_report_page.return_value = (
        [["0.20", "signal_potential"]],
        ["", "", "", ""],
        False,
        1,
    )
    request = SimpleNamespace(
        app=SimpleNamespace(state=SimpleNamespace(repository=repository))
    )
    report = app.TransactionReportRequest(columns=["spread"])

    response = app.filtered_transaction_report(
        request, report, date(2026, 11, 1), date(2026, 11, 2), page=0
    )

    response_lines = response.body.decode("utf-8").splitlines()
    assert response_lines[3] == "0.20\tsignal_potential"
    assert len(response_lines[3].split("\t")) == 2


@pytest.mark.parametrize(
    "columns",
    [
        ["average_saldo_20_minutes_100zl"],
        ["average_saldo_60_minutes_100zl"],
        ["average_saldo_20_minutes_100zl", "average_saldo_60_minutes_100zl"],
        [
            "deal_20",
            "average_saldo_20_minutes",
            "average_saldo_20_minutes_100zl",
            "transaction_100zl_deal",
            "average_saldo_60_minutes",
            "average_saldo_60_minutes_100zl",
        ],
    ],
)
def test_report_summary_length_matches_the_cpp_client_contract(
    columns: list[str],
) -> None:
    """Podsumowanie ma columns + 3 statusy + po sumie i procencie ŚREDNIO na kolumnę 100 zł.

    Klient C++ (CandleHistoryClient) sprawdza dokładnie taką liczbę pól;
    niezgodność kończyła się błędem "nieprawidłowe podsumowanie raportu".
    """
    repository = app.MarketDataRepository.__new__(app.MarketDataRepository)
    repository.database_settings = {}
    connection = Mock()
    cursor = Mock()
    connection.cursor.return_value = cursor
    cursor.fetchall.return_value = []
    definitions = [app.TRANSACTION_PAGE_COLUMNS[name] for name in columns]
    extra_sums = sum(1 for d in definitions if d.get("additional_summary"))
    aggregate_count = (
        sum(1 for d in definitions if d["summary"] is not None)
        + extra_sums
        + 2 * extra_sums
        + 2 * sum(
            name in {"deal_20", "deal_60", "transaction_100zl_deal"}
            for name in columns
        )
    )
    cursor.fetchone.return_value = tuple([Decimal("1.5")] * aggregate_count)

    with patch("app.mysql.connector.connect", return_value=connection):
        _rows, summary, _next, _pages = repository.fetch_transaction_report_page(
            date(2026, 11, 1), date(2026, 11, 2), 0, columns, {}
        )

    assert len(summary) == len(columns) + 3 + 2 * extra_sums
    extra_values = summary[len(columns) + 3:len(columns) + 3 + extra_sums]
    assert len(extra_values) == extra_sums
    assert all(value.startswith("Suma: ") for value in extra_values)
    percentage_values = summary[len(columns) + 3 + extra_sums:]
    assert len(percentage_values) == extra_sums
    assert all(value.endswith("%") for value in percentage_values)


def test_report_endpoint_returns_every_summary_field_for_value_columns() -> None:
    """Endpoint koduje wszystkie pola podsumowania, także dodatkowe sumy."""
    repository = Mock()
    repository.fetch_transaction_report_page.return_value = (
        [["1.25000", "2.50000"]],
        ["Średnia: 1", "Średnia: 2", "", "", "", "Suma: 3", "Suma: 4"],
        False,
        1,
    )
    request = SimpleNamespace(
        app=SimpleNamespace(state=SimpleNamespace(repository=repository))
    )
    report = app.TransactionReportRequest(
        columns=[
            "average_saldo_20_minutes_100zl",
            "average_saldo_60_minutes_100zl",
        ]
    )

    response = app.filtered_transaction_report(
        request, report, date(2026, 11, 1), date(2026, 11, 2), page=0
    )

    summary_line = response.body.decode().split("\n")[-1]
    assert len(summary_line.split("\t")) == 2 + 3 + 2


def test_report_endpoint_passes_selected_candle_minute_to_repository() -> None:
    """Przekazuje zwalidowany numer minuty dla dynamicznej kolumny salda."""
    repository = Mock()
    repository.fetch_transaction_report_page.return_value = (
        [["2026-11-01 08:30:00.000000", "0.00100"]],
        ["", "Suma: 0.00100"],
        False,
        1,
    )
    request = SimpleNamespace(
        app=SimpleNamespace(state=SimpleNamespace(repository=repository))
    )
    report = app.TransactionReportRequest(
        columns=["signal_datetime", "selected_candle_balance"],
        candle_minute=15,
    )

    response = app.filtered_transaction_report(
        request, report, date(2026, 11, 1), date(2026, 11, 2), page=0
    )

    assert response.status_code == 200
    repository.fetch_transaction_report_page.assert_called_once_with(
        date(2026, 11, 1),
        date(2026, 11, 2),
        0,
        ["signal_datetime", "selected_candle_balance"],
        {},
        15,
        include_pending_results=False,
        variant="original",
    )


def test_report_endpoint_requires_candle_minute_with_dynamic_column() -> None:
    """Nie pozwala wygenerować kolumny salda bez wskazanej świecy."""
    repository = Mock()
    request = SimpleNamespace(
        app=SimpleNamespace(state=SimpleNamespace(repository=repository))
    )
    report = app.TransactionReportRequest(
        columns=["signal_datetime", "selected_candle_balance"]
    )

    with pytest.raises(app.HTTPException) as exception:
        app.filtered_transaction_report(
            request, report, date(2026, 11, 1), date(2026, 11, 2), page=0
        )

    assert exception.value.status_code == 422
    repository.fetch_transaction_report_page.assert_not_called()


@pytest.mark.parametrize("invalid_minute", [True, "15", 1.5, 0, 61])
def test_report_request_requires_an_integer_minute_from_one_to_sixty(
    invalid_minute: object,
) -> None:
    """Odrzuca typy inne niż liczba całkowita oraz wartości poza zakresem."""
    with pytest.raises(ValidationError):
        app.TransactionReportRequest(
            columns=["signal_datetime", "selected_candle_balance"],
            candle_minute=invalid_minute,
        )


def test_report_endpoint_rejects_more_than_eight_column_units() -> None:
    """Odrzuca wybór przekraczający limit 8 jednostek szerokości."""
    repository = Mock()
    request = SimpleNamespace(
        app=SimpleNamespace(state=SimpleNamespace(repository=repository))
    )
    report = app.TransactionReportRequest(
        columns=[
            "product",
            "algorithm_name",
            "signal_status",
            "saldo_20_aggr_candles",
            "best_candle_20_minute",
            "deal_20",
            "saldo_60_aggr_candles",
            "deal_60",
            "transaction_saldo",
            "ai_decision_reason_msg",
            "average_saldo_20_minutes",
            "average_saldo_60_minutes",
        ]
    )

    with pytest.raises(app.HTTPException) as exception:
        app.filtered_transaction_report(
            request, report, date(2026, 11, 1), date(2026, 11, 2), page=0
        )

    assert exception.value.status_code == 422
    repository.fetch_transaction_report_page.assert_not_called()


def test_options_endpoint_returns_current_values_with_encoded_text() -> None:
    """Udostępnia dynamiczne opcje bez rozbijania tekstów zawierających separatory TSV."""
    repository = Mock()
    repository.fetch_transaction_report_options.return_value = {
        "product": [("EUR/USD", "EUR/USD"), ("", "")],
        "algorithm_name": [("Grok\t45\nv2", "Grok\t45\nv2")],
        "algorithm_name_for_product:EUR/USD": [("Grok 45", "Grok 45")],
        "ai_name": [("Verifier", "Verifier")],
        "ai_decision_reason_msg": [("ZT02", "Wyjaśnienie ZT02")],
    }
    request = SimpleNamespace(
        app=SimpleNamespace(state=SimpleNamespace(repository=repository))
    )

    response = app.transaction_report_options(request)
    response_text = response.body.decode()

    assert "product\tEUR%2FUSD\tEUR%2FUSD" in response_text
    assert (
        "algorithm_name_for_product%3AEUR%2FUSD\tGrok%2045\tGrok%2045"
        in response_text
    )
    assert (
        "algorithm_name\tGrok%09"
        "45%0Av2\tGrok%09"
        "45%0Av2"
    ) in response_text
    assert (
        "ai_decision_reason_msg\tZT02\tWyja%C5%9Bnienie%20ZT02"
        in response_text
    )
    assert (
        "ai_decision_reason_msg\t__legacy_reason__\tStary%20reason"
        in response_text
    )
    assert (
        "product\t\t%28pusta%20warto%C5%9B%C4%87%29" in response_text
    )
    assert "signal_era\tibkr\tIBKR" in response_text
    assert "signal_era\tctrader\tcTrader" in response_text
    assert "signal_era\tnew\t" not in response_text
    assert "signal_era\tlegacy\tLegacy%20%2812%20Data%29" in response_text
    assert "signal_era\told_dax40\tStare%20DAX%2040" in response_text
    assert (
        "verification_prompt_version\t__none__\tBrak%20wersji"
        in response_text
    )
    repository.fetch_transaction_report_options.assert_called_once_with()


def _run_report_queries(include_pending_results: bool, filters=None):
    """Uruchamia raport na atrapie bazy i zwraca zapytania wraz z wartościami.

    :param include_pending_results: Wartość przełącznika najnowszych transakcji.
    :param filters: Opcjonalne filtry kolumn.
    :return: Lista wywołań execute (zapytanie danych, zapytanie podsumowania).
    """
    repository = app.MarketDataRepository.__new__(app.MarketDataRepository)
    repository.database_settings = {}
    connection = Mock()
    cursor = Mock()
    connection.cursor.return_value = cursor
    cursor.fetchall.return_value = [("1", 1)]
    cursor.fetchone.return_value = (1, 1, 1)
    with patch("app.mysql.connector.connect", return_value=connection):
        repository.fetch_transaction_report_page(
            date(2026, 11, 1),
            date(2026, 11, 2),
            0,
            ["product", "deal_20"],
            filters or {},
            include_pending_results=include_pending_results,
        )
    return cursor.execute.call_args_list


def test_default_report_hides_transactions_without_20_minute_value() -> None:
    """Domyślnie odrzuca NULL, ale nie zero, i obejmuje dane oraz podsumowanie."""
    calls = _run_report_queries(False)

    for call in calls:
        assert "p.`100zl_deal_20` IS NOT NULL" in call.args[0]
    assert "100zl_deal_20` > 0" not in calls[0].args[0].split("WHERE")[1]
    assert calls[0].args[1] == (date(2026, 11, 1), date(2026, 11, 3), 11, 0)


def test_latest_transactions_toggle_removes_the_pending_filter() -> None:
    """Po włączeniu przełącznika zapytania nie wymagają wartości 20 min."""
    for call in _run_report_queries(True):
        assert "IS NOT NULL" not in call.args[0].split("WHERE")[1]


def test_pending_filter_combines_with_other_filters_without_new_values() -> None:
    """Nowy warunek nie dodaje parametrów i współpracuje z filtrami kolumn."""
    calls = _run_report_queries(False, {"product": ["EUR/USD"]})

    assert "s.product IN (%s)" in calls[0].args[0]
    assert "p.`100zl_deal_20` IS NOT NULL" in calls[0].args[0]
    assert calls[0].args[1] == (
        date(2026, 11, 1), date(2026, 11, 3), "EUR/USD", 11, 0
    )


def test_endpoint_passes_latest_transactions_flag() -> None:
    """Przekazuje pole include_pending_results z żądania do repozytorium."""
    repository = Mock()
    repository.fetch_transaction_report_page.return_value = ([], [], False, 1)
    request = SimpleNamespace(
        app=SimpleNamespace(state=SimpleNamespace(repository=repository))
    )
    report = app.TransactionReportRequest(
        columns=["signal_datetime"], include_pending_results=True
    )

    app.filtered_transaction_report(
        request, report, date(2026, 11, 1), date(2026, 11, 2), page=0
    )

    assert (
        repository.fetch_transaction_report_page.call_args.kwargs[
            "include_pending_results"
        ]
        is True
    )


@pytest.mark.parametrize(
    ("positive", "negative", "expected"),
    [
        (1, 1, "+50.00% / -50.00%"),
        (5, 0, "+100.00% / -0.00%"),
        (0, 4, "+0.00% / -100.00%"),
        (0, 0, "-"),
        (3, 1, "+75.00% / -25.00%"),
    ],
)
def test_positive_signal_percentage_ignores_zero_and_null(
    positive: int, negative: int, expected: str
) -> None:
    """Procent liczy tylko wartości dodatnie i ujemne; brak danych daje '-'."""
    assert app._format_positive_signal_percentage(positive, negative) == expected

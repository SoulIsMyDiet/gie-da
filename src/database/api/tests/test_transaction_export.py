"""Sprawdza eksport raportu transakcji: agregacje, paczkę ZIP dla LLM i PDF."""

from __future__ import annotations

import csv
import io
import os
import sys
import zipfile
from datetime import date
from decimal import Decimal
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

import pytest
from fastapi import HTTPException

os.environ.setdefault("MYSQL_HOST", "localhost")
os.environ.setdefault("MYSQL_USER", "test")
os.environ.setdefault("MYSQL_PASSWORD", "test")
os.environ.setdefault("MYSQL_DATABASE", "test")
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import app  # noqa: E402
import transaction_report_llm_export as llm_export  # noqa: E402
from transaction_report_service import NoRecordsError  # noqa: E402

START = date(2026, 11, 1)
END = date(2026, 11, 2)


class FakeCursor:
    """Kursor zwracający przygotowane wyniki zależnie od rodzaju zapytania.

    Wartość metryki transakcyjnej ma 2 z 3 wartości (jedna to NULL),
    a metryka sygnałowa 2 z 2 sygnałów.
    """

    def __init__(self, transaction_count: int = 3) -> None:
        """Zapamiętuje liczbę transakcji zwracaną przez zapytania.

        :param transaction_count: Liczba transakcji w wyniku.
        """
        self.transaction_count = transaction_count
        self.queries: list[str] = []
        self._raw_sent = False

    def execute(self, sql: str, params: tuple = ()) -> None:
        """Zapisuje zapytanie.

        :param sql: Tekst zapytania.
        :param params: Parametry zapytania.
        """
        self.queries.append(sql)
        self._raw_sent = False

    def close(self) -> None:
        """Nic nie robi; imituje zamknięcie kursora."""

    def fetchall(self) -> list[tuple]:
        """Zwraca wiersze agregacji dla ostatniego zapytania.

        :return: Wiersze zgodne z formatem agregatora.
        """
        sql = self.queries[-1]
        if "AS expanded GROUP BY" in sql:
            return []
        if "FROM (SELECT" in sql:
            grouped = "AS per_signal GROUP BY g0" in sql
        else:
            grouped = "GROUP BY 1" in sql
        prefix = ("EUR/USD",) if grouped else ()
        stats = (2, Decimal("30"), Decimal("15"), Decimal("-5"),
                 Decimal("35"), 1, 0, 1)
        empty_stats = (0, None, None, None, None, 0, 0, 0)
        if self.transaction_count == 0:
            if "FROM (SELECT" in sql:
                return [prefix + (0,) + empty_stats]
            return [prefix + (0, 0) + empty_stats]
        if "FROM (SELECT" in sql:
            return [prefix + (2,) + stats]
        return [prefix + (self.transaction_count, 2) + stats]

    def fetchmany(self, size: int) -> list[tuple]:
        """Zwraca jeden surowy wiersz z NULL-ami, a potem pustą listę.

        :param size: Rozmiar partii (ignorowany).
        :return: Partia wierszy.
        """
        if self._raw_sent:
            return []
        self._raw_sent = True
        if "CROSS JOIN" in self.queries[-1]:
            return []
        columns = llm_export.selected_raw_columns(False)
        return [tuple(None for _ in columns)]


def _make_service(cursor: FakeCursor) -> tuple:
    """Tworzy serwis eksportu z atrapą połączenia.

    :param cursor: Atrapa kursora.
    :return: Para (serwis, atrapa połączenia).
    """
    connection = Mock()
    connection.cursor.return_value = cursor
    repository = app.MarketDataRepository.__new__(app.MarketDataRepository)
    repository.database_settings = {}
    return repository.transaction_export_service(), connection


def test_llm_archive_keeps_null_as_empty_and_counts_only_present_values() -> None:
    """Brak wartości zostaje pustym polem, a null_count liczy brakujące."""
    cursor = FakeCursor()
    service, connection = _make_service(cursor)
    with patch("transaction_report_service.mysql.connector.connect",
               return_value=connection):
        content = service.build_llm_archive(
            START, END, {}, ["product"], ["transaction_100zl_deal", "deal_20"],
            False,
        )

    archive = zipfile.ZipFile(io.BytesIO(content))
    assert sorted(archive.namelist()) == [
        "README.md", "columns.csv", "summary.csv", "transaction_variants.csv",
        "transactions.csv", "variant_summary.csv",
    ]
    raw = list(csv.reader(io.StringIO(
        archive.read("transactions.csv").decode("utf-8"))))
    assert all(value == "" for value in raw[1])

    summary = list(csv.DictReader(io.StringIO(
        archive.read("summary.csv").decode("utf-8"))))
    transaction_row = next(
        row for row in summary
        if row["metric"] == "transaction_100zl_deal" and row["product"] == "EUR/USD"
    )
    assert transaction_row["value_count"] == "2"
    assert transaction_row["null_count"] == "1"
    signal_row = next(row for row in summary if row["metric"] == "deal_20"
                      and row["product"] == "EUR/USD")
    assert signal_row["null_count"] == "0"
    connection.rollback.assert_called_once()
    connection.close.assert_called_once()


def test_signal_metrics_are_deduplicated_per_signal() -> None:
    """Wartości sygnałowe są liczone podzapytaniem po unikalnych sygnałach."""
    cursor = FakeCursor()
    service, connection = _make_service(cursor)
    with patch("transaction_report_service.mysql.connector.connect",
               return_value=connection):
        service.build_llm_archive(START, END, {}, [], ["deal_20"], False)

    assert any("FROM (SELECT" in sql and "MAX(" in sql for sql in cursor.queries)
    assert all("p.`100zl_deal_20` IS NOT NULL" in sql or "WHERE" in sql
               for sql in cursor.queries)


def test_pdf_is_generated_for_grouped_report() -> None:
    """PDF powstaje i zaczyna się od nagłówka %PDF."""
    cursor = FakeCursor()
    service, connection = _make_service(cursor)
    with patch("transaction_report_service.mysql.connector.connect",
               return_value=connection):
        content = service.build_pdf(
            START, END, {}, ["product"], ["transaction_100zl_deal", "deal_60"]
        )
    assert content.startswith(b"%PDF")


def test_pdf_requires_metric_and_empty_set_is_rejected() -> None:
    """Brak wartości i pusty zbiór danych dają błędy walidacji."""
    service, connection = _make_service(FakeCursor())
    with pytest.raises(ValueError):
        service.build_pdf(START, END, {}, [], [])

    service, connection = _make_service(FakeCursor(transaction_count=0))
    with patch("transaction_report_service.mysql.connector.connect",
               return_value=connection):
        with pytest.raises(NoRecordsError):
            service.build_pdf(START, END, {}, [], ["deal_20"])


def test_unknown_dimension_and_pending_exclusion() -> None:
    """Nieznany wymiar jest odrzucany, a rekordy w toku są pomijane."""
    cursor = FakeCursor()
    service, connection = _make_service(cursor)
    with patch("transaction_report_service.mysql.connector.connect",
               return_value=connection):
        with pytest.raises(ValueError):
            service.build_pdf(START, END, {}, ["nope"], ["deal_20"])
        service.count_records(START, END, {})
    assert "100zl_deal_20` IS NOT NULL" in cursor.queries[0]


def test_export_request_validation() -> None:
    """Walidacja odrzuca złą datę, nieznaną kolumnę i zbyt długie wartości."""
    request = SimpleNamespace(
        app=SimpleNamespace(state=SimpleNamespace(repository=Mock()))
    )
    make = app.TransactionExportRequest
    with pytest.raises(HTTPException):
        app._prepare_transaction_export(request, make(), END, START)
    with pytest.raises(HTTPException):
        app._prepare_transaction_export(
            request, make(filters={"drop_table": ["x"]}), START, END)
    with pytest.raises(HTTPException):
        app._prepare_transaction_export(
            request, make(filters={"product": ["x" * 300]}), START, END)
    app._prepare_transaction_export(
        request, make(filters={"product": ["EUR/USD"]}), START, END)

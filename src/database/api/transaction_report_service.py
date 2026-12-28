"""Serwis eksportu raportu transakcji: zlicza, tworzy PDF i paczkę dla LLM."""

# Backend
from __future__ import annotations

from contextlib import contextmanager
from datetime import date, datetime, timedelta
from typing import Any, Callable, Iterator, Sequence

import mysql.connector

from transaction_report_aggregator import (
    FilteredSelection,
    GroupSummary,
    TransactionReportAggregator,
)
from transaction_report_context import ReportContext, describe_filters
from transaction_report_filters import (
    build_date_conditions,
    build_transaction_filter_conditions,
)
from transaction_reason_symbols import (
    fetch_reason_symbol_catalog,
)
from transaction_report_llm_export import ExtraCsvTable, build_llm_export_archive
from transaction_report_pdf import TransactionReportPdfBuilder
from transaction_variant_definitions import ORIGINAL_VARIANT, VARIANT_LABELS
from transaction_variant_export import (
    SUMMARY_COLUMNS,
    VARIANT_COLUMNS,
    VARIANT_README_SECTION,
    iterate_variant_rows,
    iterate_variant_summary_rows,
    variant_description_rows,
)
from transaction_variant_report_sql import build_report_from_clause

# Backend: dodatkowe pliki CSV z wariantami TP/SL (zawsze wszystkie warianty).
VARIANT_EXTRA_TABLES = (
    ExtraCsvTable(
        "transaction_variants.csv",
        [name for name, _expression, _type, _description in VARIANT_COLUMNS],
        iterate_variant_rows,
    ),
    ExtraCsvTable(
        "variant_summary.csv",
        [name for name, _description in SUMMARY_COLUMNS],
        iterate_variant_summary_rows,
    ),
)


class NoRecordsError(ValueError):
    """Zgłaszany, gdy filtry użytkownika nie dopasowały żadnych transakcji."""


class TransactionExportService:
    """Wykonuje eksporty na podstawie tych samych filtrów co tabela transakcji.

    Każdy eksport czyta dane w jednej migawce bazy (REPEATABLE READ), więc
    podsumowania i surowe rekordy są spójne mimo trwającego zapisu danych.
    """

    def __init__(
        self,
        database_settings: dict[str, Any],
        *,
        column_definitions: dict[str, dict[str, Any]],
        static_options: dict[str, list[tuple[str, str]]],
        expression_for: Callable[[str, dict[str, Any]], str],
        legacy_signal_max_id: int,
    ) -> None:
        """Zapamiętuje ustawienia bazy i definicje filtrów raportu.

        :param database_settings: Parametry połączenia z MySQL.
        :param column_definitions: Definicje kolumn raportu transakcji.
        :param static_options: Dozwolone wartości filtrów o stałej liście.
        :param expression_for: Funkcja budująca wyrażenie SQL kolumny.
        :param legacy_signal_max_id: Ostatnie ID sygnału uznawanego za legacy.
        """
        self._database_settings = database_settings
        self._column_definitions = column_definitions
        self._static_options = static_options
        self._expression_for = expression_for
        self._legacy_signal_max_id = legacy_signal_max_id
        self._reason_symbols: set[str] | None = None

    def count_records(
        self, start_date: date, end_date: date, filters: dict[str, list[str]]
    ) -> tuple[int, int]:
        """Zlicza transakcje i unikalne sygnały spełniające filtry.

        :param start_date: Początek zakresu dat sygnału (włącznie).
        :param end_date: Koniec zakresu dat sygnału (włącznie).
        :param filters: Filtry użytkownika.
        :return: Liczba transakcji i liczba unikalnych sygnałów.
        :raises ValueError: Gdy filtr zawiera nieprawidłową wartość.
        :raises mysql.connector.Error: Gdy odczyt bazy się nie powiedzie.
        """
        selection = self._selection(start_date, end_date, filters)
        with self._snapshot_cursor() as cursor:
            overall = TransactionReportAggregator(cursor, selection).aggregate(
                [], []
            )[0]
        return overall.transaction_count, overall.signal_count

    def build_pdf(
        self, start_date: date, end_date: date, filters: dict[str, list[str]],
        group_keys: list[str], metric_keys: list[str],
        variants: Sequence[str] | None = None,
    ) -> bytes:
        """Tworzy raport PDF ze statystykami grup, opcjonalnie dla kilku wariantów TP/SL.

        :param start_date: Początek zakresu dat sygnału (włącznie).
        :param end_date: Koniec zakresu dat sygnału (włącznie).
        :param filters: Filtry użytkownika.
        :param group_keys: Wymiary grupowania (do trzech poziomów).
        :param metric_keys: Analizowane wartości (co najmniej jedna).
        :param variants: Warianty TP/SL do zestawienia (domyślnie tylko oryginalna).
        :return: Zawartość pliku PDF.
        :raises ValueError: Gdy konfiguracja jest nieprawidłowa.
        :raises NoRecordsError: Gdy filtry nie dopasowały żadnych transakcji.
        :raises mysql.connector.Error: Gdy odczyt bazy się nie powiedzie.
        """
        if not metric_keys:
            raise ValueError("Raport PDF wymaga co najmniej jednej wartości.")
        variants = list(variants) if variants else [ORIGINAL_VARIANT]
        context = self._context(start_date, end_date, filters, group_keys, metric_keys)
        variant_summaries: list[tuple[str, list[GroupSummary]]] = []
        with self._snapshot_cursor() as cursor:
            for variant in variants:
                selection = self._selection(start_date, end_date, filters, variant)
                summaries = TransactionReportAggregator(cursor, selection).aggregate(
                    group_keys, metric_keys
                )
                variant_summaries.append((VARIANT_LABELS[variant], summaries))
        if all(items[0].transaction_count == 0 for _label, items in variant_summaries):
            raise NoRecordsError("Żadna transakcja nie spełnia wybranych filtrów.")
        return TransactionReportPdfBuilder(
            context, variant_summaries[0][1], variant_summaries
        ).build()

    def build_llm_archive(
        self, start_date: date, end_date: date, filters: dict[str, list[str]],
        group_keys: list[str], metric_keys: list[str], include_reasons: bool,
    ) -> bytes:
        """Tworzy paczkę ZIP (surowe dane, statystyki, słownik, README).

        :param start_date: Początek zakresu dat sygnału (włącznie).
        :param end_date: Koniec zakresu dat sygnału (włącznie).
        :param filters: Filtry użytkownika.
        :param group_keys: Wymiary grupowania statystyk.
        :param metric_keys: Analizowane wartości statystyk.
        :param include_reasons: Czy dołączyć uzasadnienia decyzji AI.
        :return: Zawartość pliku ZIP.
        :raises ValueError: Gdy konfiguracja jest nieprawidłowa lub eksport za duży.
        :raises NoRecordsError: Gdy filtry nie dopasowały żadnych transakcji.
        :raises mysql.connector.Error: Gdy odczyt bazy się nie powiedzie.
        """
        context = self._context(start_date, end_date, filters, group_keys, metric_keys)
        selection = self._selection(start_date, end_date, filters)
        with self._snapshot_cursor() as cursor:
            summaries = self._aggregate(cursor, selection, group_keys, metric_keys)
            return build_llm_export_archive(
                cursor, selection, context, summaries, include_reasons,
                extra_tables=VARIANT_EXTRA_TABLES,
                extra_description_rows=variant_description_rows(),
                extra_readme=VARIANT_README_SECTION,
            )

    @staticmethod
    def _aggregate(
        cursor: Any, selection: FilteredSelection,
        group_keys: list[str], metric_keys: list[str],
    ) -> list[GroupSummary]:
        """Liczy statystyki i odrzuca pusty zbiór danych.

        :param cursor: Kursor w migawce bazy.
        :param selection: Warunki filtrowania.
        :param group_keys: Wymiary grupowania.
        :param metric_keys: Analizowane wartości.
        :return: Podsumowania poziomów 0..N.
        :raises NoRecordsError: Gdy żadna transakcja nie spełnia filtrów.
        """
        summaries = TransactionReportAggregator(cursor, selection).aggregate(
            group_keys, metric_keys
        )
        if summaries[0].transaction_count == 0:
            raise NoRecordsError("Żadna transakcja nie spełnia wybranych filtrów.")
        return summaries

    def _context(
        self, start_date: date, end_date: date, filters: dict[str, list[str]],
        group_keys: list[str], metric_keys: list[str],
    ) -> ReportContext:
        """Buduje opis raportu pokazywany w nagłówkach plików.

        :param start_date: Początek zakresu dat.
        :param end_date: Koniec zakresu dat.
        :param filters: Filtry użytkownika.
        :param group_keys: Wymiary grupowania.
        :param metric_keys: Analizowane wartości.
        :return: Niezmienny opis raportu.
        """
        return ReportContext(
            start_date=start_date,
            end_date=end_date,
            filter_lines=describe_filters(filters, self._static_options),
            raw_filters={key: list(values) for key, values in filters.items()},
            group_keys=tuple(group_keys),
            metric_keys=tuple(metric_keys),
            generated_at=datetime.now(),
        )

    def _selection(
        self, start_date: date, end_date: date, filters: dict[str, list[str]],
        variant: str = ORIGINAL_VARIANT,
    ) -> FilteredSelection:
        """Buduje warunki SQL wspólne z tabelą; rekordy "w toku" są pomijane.

        :param start_date: Początek zakresu dat (włącznie).
        :param end_date: Koniec zakresu dat (włącznie).
        :param filters: Filtry użytkownika.
        :param variant: Wariant TP/SL, względem którego liczone są filtry i wartości.
        :return: Klauzula WHERE z parametrami.
        :raises ValueError: Gdy filtr zawiera nieprawidłową wartość.
        """
        conditions, values = build_date_conditions(
            start_date, end_date + timedelta(days=1), False
        )
        reason_symbols = None
        if filters.get("ai_decision_reason_msg"):
            reason_symbols = self._fetch_reason_symbols()
        filter_conditions, filter_values = build_transaction_filter_conditions(
            filters,
            column_definitions=self._column_definitions,
            static_options=self._static_options,
            expression_for=self._expression_for,
            legacy_signal_max_id=self._legacy_signal_max_id,
            reason_symbols=reason_symbols,
        )
        conditions.extend(filter_conditions)
        values.extend(filter_values)
        return FilteredSelection(
            "WHERE " + " AND ".join(conditions), tuple(values),
            build_report_from_clause(variant),
        )

    def _fetch_reason_symbols(self) -> set[str]:
        """Pobiera raz na eksport symbole do walidacji i filtrowania reasonów.

        Returns:
            Symbole znajdujące się w tabeli słownikowej.

        Raises:
            mysql.connector.Error: Gdy MySQL nie udostępni katalogu symboli.
            ValueError: Gdy katalog zawiera nieprawidłową pozycję.
        """
        if self._reason_symbols is not None:
            return self._reason_symbols

        connection = mysql.connector.connect(**self._database_settings)
        try:
            cursor = connection.cursor()
            try:
                reason_symbols = {
                    symbol
                    for symbol, _explanation in fetch_reason_symbol_catalog(
                        cursor
                    )
                }
                self._reason_symbols = reason_symbols
            finally:
                cursor.close()
        finally:
            connection.close()
        return reason_symbols

    @contextmanager
    def _snapshot_cursor(self) -> Iterator[Any]:
        """Otwiera kursor w spójnej migawce bazy i zawsze zamyka połączenie.

        :return: Kursor MySQL tylko do odczytu.
        """
        connection = mysql.connector.connect(**self._database_settings)
        try:
            connection.start_transaction(
                consistent_snapshot=True, isolation_level="REPEATABLE READ"
            )
            cursor = connection.cursor()
            try:
                yield cursor
            finally:
                cursor.close()
                connection.rollback()
        finally:
            connection.close()

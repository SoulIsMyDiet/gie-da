"""Agregacje raportu transakcji: grupowanie wielopoziomowe i statystyki."""

# Backend
from __future__ import annotations

import re
from dataclasses import dataclass, field
from decimal import Decimal
from typing import Any

from transaction_report_catalog import (
    ANALYZED_METRICS,
    GROUPING_DIMENSIONS,
    LEVEL_SIGNAL,
    MAX_GROUP_LEVELS,
    MISSING_GROUP_LABEL,
)
from transaction_report_filters import TRANSACTION_REPORT_FROM_CLAUSE

# Liczba kolumn statystyk zwracanych dla jednej wartości w zapytaniu SQL.
STATISTIC_COLUMN_COUNT = 8


@dataclass(frozen=True)
class FilteredSelection:
    """Opisuje zbiór rekordów wybrany filtrami użytkownika.

    :param where_clause: Gotowa klauzula WHERE z symbolami %s.
    :param values: Wartości parametrów klauzuli WHERE.
    """

    where_clause: str
    values: tuple[Any, ...]
    # Klauzula FROM: dla wariantu alternatywnego zawiera tabelę pochodną z jego wynikami.
    from_clause: str = TRANSACTION_REPORT_FROM_CLAUSE


@dataclass
class MetricStatistics:
    """Statystyki jednej wartości w jednej grupie.

    NULL (brak danych) nie jest zerem: nie wchodzi do liczby ani średniej.

    :param value_count: Liczba rekordów z wyliczoną wartością (mianownik średniej).
    :param null_count: Liczba rekordów bez wartości (NULL).
    :param total: Suma wartości lub None, gdy brak danych.
    :param mean: Średnia arytmetyczna lub None, gdy brak danych.
    :param minimum: Najmniejsza wartość lub None.
    :param maximum: Największa wartość lub None.
    :param positive_count: Liczba wartości większych od zera.
    :param zero_count: Liczba wartości równych zero (prawdziwe zero).
    :param negative_count: Liczba wartości mniejszych od zera.
    """

    value_count: int
    null_count: int
    total: Decimal | None
    mean: Decimal | None
    minimum: Decimal | None
    maximum: Decimal | None
    positive_count: int
    zero_count: int
    negative_count: int


@dataclass
class GroupSummary:
    """Podsumowanie jednej grupy (ścieżki wartości wymiarów grupowania).

    :param keys: Wartości kolejnych wymiarów; pusta krotka to całość danych.
    :param transaction_count: Liczba transakcji w grupie.
    :param signal_count: Liczba unikalnych sygnałów w grupie.
    :param statistics: Statystyki według klucza wartości.
    """

    keys: tuple[str, ...]
    transaction_count: int
    signal_count: int
    statistics: dict[str, MetricStatistics] = field(default_factory=dict)


def _natural_sort_key(keys: tuple[str, ...]) -> list[Any]:
    """Tworzy klucz sortowania, w którym liczby (np. ID promptów) rosną naturalnie.

    :param keys: Ścieżka wartości grupy.
    :return: Lista porównywalnych fragmentów.
    """
    parts: list[Any] = []
    for key in keys:
        parts.append([
            (0, int(chunk), "") if chunk.isdigit() else (1, 0, chunk.casefold())
            for chunk in re.split(r"(\d+)", key)
            if chunk != ""
        ])
    return parts


def _to_decimal(value: Any) -> Decimal | None:
    """Zamienia wynik SQL na Decimal, zachowując NULL jako None.

    :param value: Wartość zwrócona przez sterownik MySQL.
    :return: Decimal albo None dla NULL.
    """
    if value is None:
        return None
    return value if isinstance(value, Decimal) else Decimal(str(value))


def _statistic_columns(expression: str) -> str:
    """Buduje listę kolumn statystyk SQL dla jednego wyrażenia.

    :param expression: Wyrażenie SQL wartości.
    :return: Fragment SELECT z liczbą, sumą, średnią, min, max i znakami.
    """
    return (
        f"COUNT({expression}), SUM({expression}), AVG({expression}), "
        f"MIN({expression}), MAX({expression}), "
        f"COALESCE(SUM({expression} > 0), 0), "
        f"COALESCE(SUM({expression} = 0), 0), "
        f"COALESCE(SUM({expression} < 0), 0)"
    )


class TransactionReportAggregator:
    """Liczy statystyki grup dla wybranego zbioru transakcji.

    Wartości na poziomie sygnału (np. wartość 20 min) są liczone po
    unikalnych sygnałach w grupie, aby wiele transakcji jednego sygnału
    nie zawyżało sum i nie zniekształcało średnich.
    """

    def __init__(self, cursor: Any, selection: FilteredSelection) -> None:
        """Zapamiętuje kursor bazy i wybrany zbiór rekordów.

        :param cursor: Aktywny kursor MySQL.
        :param selection: Warunki filtrowania wybrane przez użytkownika.
        """
        self._cursor = cursor
        self._selection = selection

    def aggregate(
        self, group_keys: list[str], metric_keys: list[str]
    ) -> list[GroupSummary]:
        """Liczy podsumowania dla całości oraz dla każdego poziomu grupowania.

        :param group_keys: Klucze wymiarów (od najwyższego poziomu).
        :param metric_keys: Klucze analizowanych wartości.
        :return: Podsumowania poziomów 0..N; poziom 0 to całość danych.
        :raises ValueError: Gdy klucz wymiaru lub wartości jest nieznany.
        """
        self._validate_keys(group_keys, metric_keys)
        summaries: list[GroupSummary] = []
        for level in range(len(group_keys) + 1):
            summaries.extend(
                self._aggregate_level(group_keys[:level], metric_keys)
            )
        return summaries

    @staticmethod
    def _validate_keys(group_keys: list[str], metric_keys: list[str]) -> None:
        """Sprawdza poprawność kluczy zanim trafią do zapytania SQL.

        :param group_keys: Klucze wymiarów grupowania.
        :param metric_keys: Klucze analizowanych wartości.
        :raises ValueError: Gdy klucz jest nieznany, powtórzony lub jest ich za dużo.
        """
        if len(group_keys) > MAX_GROUP_LEVELS:
            raise ValueError(
                f"Grupowanie może mieć najwyżej {MAX_GROUP_LEVELS} poziomy."
            )
        if len(set(group_keys)) != len(group_keys):
            raise ValueError("Wymiary grupowania nie mogą się powtarzać.")
        if len(set(metric_keys)) != len(metric_keys):
            raise ValueError("Analizowane wartości nie mogą się powtarzać.")
        if any(key not in GROUPING_DIMENSIONS for key in group_keys):
            raise ValueError("Nieobsługiwany wymiar grupowania.")
        if any(key not in ANALYZED_METRICS for key in metric_keys):
            raise ValueError("Nieobsługiwana analizowana wartość.")

    def _aggregate_level(
        self, group_keys: list[str], metric_keys: list[str]
    ) -> list[GroupSummary]:
        """Liczy grupy dla jednej długości ścieżki grupowania.

        :param group_keys: Wymiary tego poziomu (pusta lista = całość).
        :param metric_keys: Klucze analizowanych wartości.
        :return: Posortowane podsumowania grup tego poziomu.
        """
        transaction_metrics = [
            key for key in metric_keys
            if ANALYZED_METRICS[key].level != LEVEL_SIGNAL
        ]
        signal_metrics = [
            key for key in metric_keys
            if ANALYZED_METRICS[key].level == LEVEL_SIGNAL
        ]
        group_count = len(group_keys)
        groups: dict[tuple[str, ...], GroupSummary] = {}

        for row in self._fetch_transaction_rows(group_keys, transaction_metrics):
            keys = tuple(row[:group_count])
            transaction_count = int(row[group_count])
            summary = GroupSummary(
                keys, transaction_count, int(row[group_count + 1])
            )
            offset = group_count + 2
            for metric_key in transaction_metrics:
                summary.statistics[metric_key] = self._read_statistics(
                    row[offset:offset + STATISTIC_COLUMN_COUNT],
                    transaction_count,
                )
                offset += STATISTIC_COLUMN_COUNT
            groups[keys] = summary

        if signal_metrics:
            for row in self._fetch_signal_rows(group_keys, signal_metrics):
                keys = tuple(row[:group_count])
                summary = groups.get(keys)
                if summary is None:
                    continue
                offset = group_count + 1
                for metric_key in signal_metrics:
                    summary.statistics[metric_key] = self._read_statistics(
                        row[offset:offset + STATISTIC_COLUMN_COUNT],
                        summary.signal_count,
                    )
                    offset += STATISTIC_COLUMN_COUNT

        for summary in groups.values():
            # Backend: kolejność statystyk zgodna z kolejnością wybraną przez użytkownika.
            summary.statistics = {
                key: summary.statistics[key]
                for key in metric_keys if key in summary.statistics
            }
        return sorted(
            groups.values(), key=lambda item: _natural_sort_key(item.keys)
        )

    def _group_select(self, group_keys: list[str]) -> list[str]:
        """Buduje wyrażenia grup z jawną etykietą dla wartości NULL.

        :param group_keys: Klucze wymiarów.
        :return: Wyrażenia SQL zwracające tekst.
        """
        return [
            f"COALESCE(CAST({GROUPING_DIMENSIONS[key].expression} AS CHAR), "
            f"'{MISSING_GROUP_LABEL}')"
            for key in group_keys
        ]

    def _fetch_transaction_rows(
        self, group_keys: list[str], metric_keys: list[str]
    ) -> list[tuple[Any, ...]]:
        """Pobiera liczności i statystyki wartości na poziomie transakcji.

        :param group_keys: Klucze wymiarów grupowania.
        :param metric_keys: Wartości liczone po transakcjach.
        :return: Wiersze: grupy, liczba transakcji, liczba sygnałów, statystyki.
        """
        select_parts = self._group_select(group_keys)
        select_parts += ["COUNT(*)", "COUNT(DISTINCT s.id)"]
        select_parts += [
            _statistic_columns(ANALYZED_METRICS[key].expression)
            for key in metric_keys
        ]
        group_by = ""
        if group_keys:
            ordinals = ", ".join(str(i + 1) for i in range(len(group_keys)))
            group_by = f"GROUP BY {ordinals}"
        self._cursor.execute(
            f"SELECT {', '.join(select_parts)} "
            f"{self._selection.from_clause} "
            f"{self._selection.where_clause} {group_by}",
            self._selection.values,
        )
        return list(self._cursor.fetchall())

    def _fetch_signal_rows(
        self, group_keys: list[str], metric_keys: list[str]
    ) -> list[tuple[Any, ...]]:
        """Pobiera statystyki wartości sygnałowych po unikalnych sygnałach.

        :param group_keys: Klucze wymiarów grupowania.
        :param metric_keys: Wartości liczone po sygnałach.
        :return: Wiersze: grupy oraz statystyki każdej wartości.
        """
        group_count = len(group_keys)
        inner_parts = [
            f"{expression} AS g{index}"
            for index, expression in enumerate(self._group_select(group_keys))
        ]
        inner_parts.append("s.id AS signal_row_id")
        inner_parts += [
            # Wartość sygnału jest taka sama dla wszystkich jego transakcji,
            # więc MAX tylko scala duplikaty w obrębie grupy.
            f"MAX({ANALYZED_METRICS[key].expression}) AS m{index}"
            for index, key in enumerate(metric_keys)
        ]
        inner_ordinals = ", ".join(str(i + 1) for i in range(group_count + 1))
        outer_parts = [f"g{i}" for i in range(group_count)]
        outer_parts.append("COUNT(*)")
        outer_parts += [
            _statistic_columns(f"m{index}") for index in range(len(metric_keys))
        ]
        outer_group_by = ""
        if group_count:
            outer_group_by = "GROUP BY " + ", ".join(
                f"g{i}" for i in range(group_count)
            )
        self._cursor.execute(
            f"SELECT {', '.join(outer_parts)} FROM ("
            f"SELECT {', '.join(inner_parts)} "
            f"{self._selection.from_clause} "
            f"{self._selection.where_clause} GROUP BY {inner_ordinals}"
            f") AS per_signal {outer_group_by}",
            self._selection.values,
        )
        return list(self._cursor.fetchall())

    @staticmethod
    def _read_statistics(
        columns: tuple[Any, ...] | list[Any], record_count: int
    ) -> MetricStatistics:
        """Zamienia kolumny SQL na obiekt statystyk.

        :param columns: Osiem kolumn: liczba, suma, średnia, min, max, +, 0, -.
        :param record_count: Liczba rekordów w populacji (transakcji lub sygnałów).
        :return: Statystyki, w których brak danych pozostaje None.
        """
        value_count = int(columns[0])
        return MetricStatistics(
            value_count=value_count,
            null_count=max(record_count - value_count, 0),
            total=_to_decimal(columns[1]),
            mean=_to_decimal(columns[2]),
            minimum=_to_decimal(columns[3]),
            maximum=_to_decimal(columns[4]),
            positive_count=int(columns[5]),
            zero_count=int(columns[6]),
            negative_count=int(columns[7]),
        )

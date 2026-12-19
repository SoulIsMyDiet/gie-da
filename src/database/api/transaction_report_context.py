"""Wspólny opis konfiguracji raportu transakcji używany przez PDF i CSV."""

# Backend
from __future__ import annotations

from dataclasses import dataclass
from datetime import date, datetime
from typing import Iterable

from transaction_report_catalog import FILTER_LABELS


@dataclass(frozen=True)
class ReportContext:
    """Opisuje zakres i ustawienia raportu pokazywane w nagłówkach plików.

    :param start_date: Początek zakresu dat sygnałów (włącznie).
    :param end_date: Koniec zakresu dat sygnałów (włącznie).
    :param filter_lines: Czytelne opisy filtrów, np. "Instrument: EUR/USD".
    :param raw_filters: Filtry w postaci technicznej (klucz -> wartości).
    :param group_keys: Klucze wymiarów grupowania.
    :param metric_keys: Klucze analizowanych wartości.
    :param generated_at: Moment wygenerowania raportu.
    """

    start_date: date
    end_date: date
    filter_lines: tuple[str, ...]
    raw_filters: dict[str, list[str]]
    group_keys: tuple[str, ...]
    metric_keys: tuple[str, ...]
    generated_at: datetime


def describe_filters(
    filters: dict[str, list[str]],
    static_options: dict[str, Iterable[tuple[str, str]]],
) -> tuple[str, ...]:
    """Zamienia filtry techniczne na czytelne opisy dla użytkownika.

    :param filters: Wybrane wartości według klucza filtra.
    :param static_options: Pary (wartość, etykieta) filtrów o stałej liście.
    :return: Opisy w postaci "Etykieta: wartość 1, wartość 2".
    """
    lines: list[str] = []
    for key, values in filters.items():
        if not values:
            continue
        labels_by_value = dict(static_options.get(key, ()))
        if key == "verification_prompt_version":
            labels_by_value["__none__"] = "Brak wersji"
        readable = ", ".join(labels_by_value.get(value, value) for value in values)
        lines.append(f"{FILTER_LABELS.get(key, key)}: {readable}")
    return tuple(lines)

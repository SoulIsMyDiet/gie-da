"""Eksport danych transakcji do paczki ZIP przeznaczonej dla modeli LLM."""

# Backend
from __future__ import annotations

import csv
import io
import itertools
import zipfile
from dataclasses import dataclass
from datetime import date, datetime
from decimal import Decimal
from typing import Any, Callable, Iterable, Iterator, Sequence

from transaction_report_aggregator import (
    FilteredSelection,
    GroupSummary,
)
from transaction_report_catalog import (
    ANALYZED_METRICS,
    GROUPING_DIMENSIONS,
    LEVEL_SIGNAL,
    LEVEL_TRANSACTION,
    MISSING_GROUP_LABEL,
)
from transaction_report_context import ReportContext
from transaction_report_filters import TRANSACTION_REPORT_FROM_CLAUSE

# Liczba wierszy pobieranych z bazy jednym wywołaniem (oszczędza pamięć).
FETCH_BATCH_SIZE = 5000

# Górna granica liczby wierszy surowego CSV; chroni pamięć i limity LLM.
MAX_RAW_EXPORT_ROWS = 200_000

LEVEL_DECISION = "decision"


class ExportTooLargeError(ValueError):
    """Zgłaszany, gdy eksport zawierałby więcej wierszy niż dopuszczalny limit."""


@dataclass(frozen=True)
class RawColumn:
    """Opisuje jedną kolumnę pliku transactions.csv.

    :param name: Nazwa kolumny w nagłówku CSV.
    :param expression: Wyrażenie SQL.
    :param data_type: Typ: integer, decimal, text, datetime lub boolean.
    :param level: Poziom danych: transaction, signal lub decision.
    :param description: Opis znaczenia i jednostki (trafia do columns.csv).
    :param optional: True, gdy kolumna jest dołączana tylko na życzenie.
    """

    name: str
    expression: str
    data_type: str
    level: str
    description: str
    optional: bool = False


T, S, D = LEVEL_TRANSACTION, LEVEL_SIGNAL, LEVEL_DECISION

RAW_COLUMNS: tuple[RawColumn, ...] = (
    RawColumn("transaction_id", "t.id", "integer", T, "Identyfikator transakcji (klucz główny wiersza)."),
    RawColumn("signal_id", "s.id", "integer", S, "Identyfikator sygnału; jeden sygnał może mieć wiele transakcji."),
    RawColumn("signal_datetime", "s.`datetime`", "datetime", S, "Czas sygnału zapisany w tabeli signals (ISO 8601)."),
    RawColumn("product", "s.product", "text", S, "Instrument."),
    RawColumn("algorithm_name", "s.algorithm_name", "text", S, "Algorytm, który wygenerował sygnał."),
    RawColumn("signal_direction", "s.`signal`", "text", S, "Kierunek sygnału: long lub short."),
    RawColumn("signal_price", "s.price", "decimal", S, "Cena instrumentu w chwili sygnału."),
    RawColumn("verifier_id", "t.verifier_id", "text", T, "Identyfikator weryfikatora transakcji."),
    RawColumn("transaction_mode", "t.`mode`", "text", T, "Tryb transakcji: aggressive lub moderate."),
    RawColumn("ai_decision_direction", "t.ai_decision_status", "text", T, "Kierunek transakcji ustalony po decyzji AI: long lub short."),
    RawColumn("transaction_status", "t.transaction_status", "text", T, "Status: awaiting, in progress, closed lub canceled."),
    RawColumn("open_price", "t.open_price", "decimal", T, "Cena otwarcia transakcji."),
    RawColumn("stop_loss_price", "t.stop_loss_price", "decimal", T, "Cena stop loss."),
    RawColumn("take_profit_price", "t.take_profit_price", "decimal", T, "Cena take profit."),
    RawColumn("true_spread", "t.true_spread", "decimal", T, "Spread transakcji w punktach ceny."),
    RawColumn("time_to_open", "t.time_to_open", "integer", T, "Czas od sygnału do otwarcia (jednostka jak w tabeli transactions)."),
    RawColumn("time_from_open_to_close", "t.time_from_open_to_close", "integer", T, "Czas od otwarcia do zamknięcia (jednostka jak w tabeli transactions); puste, gdy transakcja nie jest zamknięta."),
    RawColumn("signal_close_utc", "t.signal_close_utc", "datetime", T, "Moment zamknięcia świecy sygnału (UTC)."),
    RawColumn("calculation_start_utc", "t.calculation_start_utc", "datetime", T, "Początek liczenia transakcji (UTC)."),
    RawColumn("opened_at_utc", "t.opened_at_utc", "datetime", T, "Moment otwarcia transakcji (UTC); puste, gdy nie otwarto."),
    RawColumn("closed_at_utc", "t.closed_at_utc", "datetime", T, "Moment zamknięcia transakcji (UTC); puste, gdy nie zamknięto."),
    RawColumn("transaction_saldo", "t.transaction_saldo", "decimal", T, "Wynik zamkniętej transakcji w punktach ceny; puste do czasu zamknięcia."),
    RawColumn("transaction_100zl_deal", "t.transaction_100zl_deal", "decimal", T, "Wynik zamkniętej transakcji w PLN przy depozycie 100 zł i dźwigni 30; puste do czasu zamknięcia."),
    RawColumn("ai_decision_id", "ad.id", "integer", D, "Identyfikator ostatniej wersji decyzji AI; puste, gdy brak decyzji."),
    RawColumn("ai_decision_version", "ad.`version`", "integer", D, "Numer wersji decyzji AI (używana jest najnowsza)."),
    RawColumn("ai_name", "ad.ai_name", "text", D, "Nazwa AI weryfikującego."),
    RawColumn("ai_provider_id", "ad.provider_id", "text", D, "Dostawca modelu AI."),
    RawColumn("ai_model_id", "ad.model_id", "text", D, "Identyfikator modelu AI."),
    RawColumn("ai_decision", "ad.ai_decision", "text", D, "Decyzja AI: accept lub decline."),
    RawColumn("ai_pts", "ad.ai_pts", "integer", D, "Punkty nadane przez AI, 1-100."),
    RawColumn("verification_prompt_id", "ad.prompt_id", "integer", D, "Wewnętrzne ID rodziny promptu użytego w decyzji; puste, gdy brak."),
    RawColumn("verification_prompt_version", "CONCAT(pv.major_version, '.', pv.minor_version)", "text", D, "Wersja promptu (major.minor) faktycznie użytego w decyzji; puste, gdy brak."),
    RawColumn("prompt_version_id", "ad.prompt_version_id", "integer", D, "ID wersji promptu w historii; puste, gdy brak."),
    RawColumn("ai_verified_at_utc", "ad.verified_at_utc", "datetime", D, "Moment weryfikacji przez AI (UTC)."),
    RawColumn("ai_decision_reason", "ad.ai_decision_reason_msg", "text", D, "Uzasadnienie decyzji AI (dołączane tylko na życzenie).", optional=True),
    RawColumn("signal_potential_calculated", "p.potential_calculated", "boolean", S, "1, gdy potencjał sygnału został już wyliczony."),
    RawColumn("signal_average_spread", "p.average_spread", "decimal", S, "Średni spread sygnału w punktach ceny."),
    RawColumn("signal_saldo_20_aggr_candles", "p.saldo_20_aggr_candles", "decimal", S, "Najlepsze zagregowane saldo w oknie 20 min (punkty ceny); puste, gdy niewyliczone."),
    RawColumn("signal_average_saldo_20_minutes", "p.average_saldo_20_minutes", "decimal", S, "Średnie saldo w oknie 20 min (punkty ceny)."),
    RawColumn("signal_best_candle_20_minute", "p.best_candle_20_minute", "integer", S, "Numer świecy (1-20) z najlepszym saldem."),
    RawColumn("signal_deal_20_pln", "p.`100zl_deal_20`", "decimal", S, "Wartość sygnału 20 min w PLN (depozyt 100 zł, dźwignia 30); puste, gdy niewyliczone."),
    RawColumn("signal_saldo_60_aggr_candles", "p.saldo_60_aggr_candles", "decimal", S, "Najlepsze zagregowane saldo w oknie 60 min (punkty ceny); puste, gdy niewyliczone."),
    RawColumn("signal_average_saldo_60_minutes", "p.average_saldo_60_minutes", "decimal", S, "Średnie saldo w oknie 60 min (punkty ceny)."),
    RawColumn("signal_best_candle_60_minute", "p.best_candle_60_minute", "integer", S, "Numer świecy (1-60) z najlepszym saldem."),
    RawColumn("signal_deal_60_pln", "p.`100zl_deal_60`", "decimal", S, "Wartość sygnału 60 min w PLN (depozyt 100 zł, dźwignia 30); puste, gdy niewyliczone."),
)

# Kolumny pliku summary.csv inne niż wymiary grupowania.
SUMMARY_FIXED_COLUMNS: tuple[tuple[str, str, str], ...] = (
    ("group_level", "integer", "Liczba poziomów grupowania w wierszu; 0 oznacza wszystkie rekordy."),
    ("transaction_count", "integer", "Liczba transakcji w grupie."),
    ("signal_count", "integer", "Liczba unikalnych sygnałów w grupie."),
    ("metric", "text", "Klucz analizowanej wartości (opis w pliku README.md)."),
    ("metric_level", "text", "signal: liczone po unikalnych sygnałach grupy; transaction: po transakcjach."),
    ("value_count", "integer", "Liczba rekordów z wyliczoną wartością; mianownik średniej."),
    ("null_count", "integer", "Liczba rekordów bez wartości (NULL, brak danych); to nie są zera."),
    ("mean", "decimal", "Średnia arytmetyczna wartości niepustych; puste, gdy brak danych."),
    ("sum", "decimal", "Suma wartości niepustych; puste, gdy brak danych."),
    ("min", "decimal", "Najmniejsza wartość; puste, gdy brak danych."),
    ("max", "decimal", "Największa wartość; puste, gdy brak danych."),
    ("positive_count", "integer", "Liczba wartości większych od zera."),
    ("zero_count", "integer", "Liczba wartości równych dokładnie zero."),
    ("negative_count", "integer", "Liczba wartości mniejszych od zera."),
)


def format_csv_value(value: Any) -> str:
    """Zamienia wartość z bazy na tekst CSV; NULL zostaje pustym polem.

    :param value: Wartość zwrócona przez MySQL.
    :return: Tekst pola; liczby bez notacji wykładniczej, daty w ISO 8601.
    """
    if value is None:
        return ""
    if isinstance(value, bool):
        return "1" if value else "0"
    if isinstance(value, Decimal):
        return format(value, "f")
    if isinstance(value, datetime):
        return value.isoformat()
    if isinstance(value, date):
        return value.isoformat()
    return str(value)


def selected_raw_columns(include_reasons: bool) -> list[RawColumn]:
    """Wybiera kolumny surowego pliku zależnie od opcji użytkownika.

    :param include_reasons: Czy dołączyć uzasadnienia decyzji AI.
    :return: Lista kolumn w kolejności zapisu.
    """
    return [
        column for column in RAW_COLUMNS if include_reasons or not column.optional
    ]


def iterate_raw_rows(
    cursor: Any, selection: FilteredSelection, columns: list[RawColumn]
) -> Iterator[tuple[Any, ...]]:
    """Strumieniowo pobiera surowe transakcje spełniające filtry.

    :param cursor: Aktywny kursor MySQL.
    :param selection: Warunki filtrowania wybrane przez użytkownika.
    :param columns: Kolumny do pobrania.
    :return: Iterator wierszy w kolejności czasu sygnału.
    """
    select_list = ", ".join(column.expression for column in columns)
    cursor.execute(
        f"SELECT {select_list} {selection.from_clause} "
        f"{selection.where_clause} ORDER BY s.`datetime`, s.id, t.id",
        selection.values,
    )
    while True:
        batch = cursor.fetchmany(FETCH_BATCH_SIZE)
        if not batch:
            return
        yield from batch


def _write_csv(
    archive: zipfile.ZipFile, name: str, header: list[str], rows: Iterator[list[str]]
) -> None:
    """Zapisuje plik CSV (UTF-8, separator przecinek) bezpośrednio do archiwum.

    :param archive: Otwarte archiwum ZIP.
    :param name: Nazwa pliku w archiwum.
    :param header: Nagłówek kolumn.
    :param rows: Wiersze już sformatowane jako tekst.
    """
    with archive.open(name, "w") as raw_stream:
        text_stream = io.TextIOWrapper(raw_stream, encoding="utf-8", newline="")
        writer = csv.writer(text_stream, lineterminator="\n")
        writer.writerow(header)
        writer.writerows(rows)
        text_stream.flush()
        text_stream.detach()


def _summary_rows(
    summaries: list[GroupSummary], context: ReportContext
) -> Iterator[list[str]]:
    """Zamienia podsumowania grup na wiersze summary.csv (format długi).

    :param summaries: Podsumowania wszystkich poziomów grupowania.
    :param context: Konfiguracja raportu.
    :return: Wiersze CSV: po jednym na grupę i wartość.
    """
    group_count = len(context.group_keys)
    for summary in summaries:
        group_cells = list(summary.keys) + [""] * (group_count - len(summary.keys))
        base = group_cells + [
            str(len(summary.keys)),
            str(summary.transaction_count),
            str(summary.signal_count),
        ]
        if not summary.statistics:
            yield base + [""] * 11
            continue
        for metric_key, stats in summary.statistics.items():
            metric = ANALYZED_METRICS[metric_key]
            yield base + [
                metric_key,
                metric.level,
                str(stats.value_count),
                str(stats.null_count),
                format_csv_value(stats.mean),
                format_csv_value(stats.total),
                format_csv_value(stats.minimum),
                format_csv_value(stats.maximum),
                str(stats.positive_count),
                str(stats.zero_count),
                str(stats.negative_count),
            ]


def _columns_description_rows(
    raw_columns: list[RawColumn], context: ReportContext
) -> Iterator[list[str]]:
    """Buduje słownik kolumn dla plików transactions.csv i summary.csv.

    :param raw_columns: Kolumny zapisane w transactions.csv.
    :param context: Konfiguracja raportu.
    :return: Wiersze słownika: plik, kolumna, typ, poziom, opis.
    """
    for column in raw_columns:
        yield ["transactions.csv", column.name, column.data_type, column.level, column.description]
    for key in context.group_keys:
        dimension = GROUPING_DIMENSIONS[key]
        yield [
            "summary.csv", key, "text", "group",
            f"Wymiar grupowania: {dimension.label}. Puste = grupa nadrzędna; "
            f"{MISSING_GROUP_LABEL} = brak wartości w danych.",
        ]
    for name, data_type, description in SUMMARY_FIXED_COLUMNS:
        yield ["summary.csv", name, data_type, "summary", description]


def _build_readme(
    context: ReportContext, raw_columns: list[RawColumn],
    total_transactions: int, total_signals: int,
) -> str:
    """Tworzy opis paczki: filtry, definicje, jednostki i zasady liczenia.

    :param context: Konfiguracja raportu.
    :param raw_columns: Kolumny zapisane w transactions.csv.
    :param total_transactions: Liczba transakcji w eksporcie.
    :param total_signals: Liczba unikalnych sygnałów w eksporcie.
    :return: Treść README.md.
    """
    filters = "\n".join(f"- {line}" for line in context.filter_lines) or "- (brak dodatkowych filtrów)"
    groups = " -> ".join(
        f"{key} ({GROUPING_DIMENSIONS[key].label})" for key in context.group_keys
    ) or "(brak grupowania)"
    metrics = "\n".join(
        f"- `{key}` - {ANALYZED_METRICS[key].label}; poziom: {ANALYZED_METRICS[key].level}; "
        f"jednostka: {ANALYZED_METRICS[key].unit}"
        for key in context.metric_keys
    ) or "- (nie wybrano wartości do podsumowań)"
    return f"""# Eksport transakcji do analizy

Wygenerowano: {context.generated_at.isoformat(timespec="seconds")}
Zakres dat sygnałów: {context.start_date.isoformat()} - {context.end_date.isoformat()} (włącznie)
Liczba transakcji: {total_transactions}
Liczba unikalnych sygnałów: {total_signals}

## Zastosowane filtry
{filters}
- Pominięto sygnały, dla których wartość 20 min nie została jeszcze wyliczona (rekordy "w toku").
- Filtry dotyczą całego zbioru, a nie tylko jednej strony tabeli.

## Pliki
- `transactions.csv` - surowe dane: jeden wiersz = jedna transakcja ({len(raw_columns)} kolumn). Pozwala na samodzielną analizę.
- `summary.csv` - gotowe statystyki według grupowania: {groups}. Służy do weryfikacji własnych obliczeń.
- `columns.csv` - słownik kolumn (typ, poziom danych, opis).
- `README.md` - ten plik.

## Analizowane wartości w summary.csv
{metrics}

## Zasady, które trzeba znać, aby nie wyciągnąć błędnych wniosków
1. Puste pole w CSV oznacza NULL (brak danych), a NIE zero. Zero jest zapisane jako `0`.
2. Średnia (`mean`) jest liczona tylko z rekordów niepustych; jej mianownikiem jest `value_count`, a nie liczba wszystkich rekordów. `null_count` mówi, ilu rekordów brakuje.
3. Jeden sygnał może mieć wiele transakcji (różni weryfikatorzy i tryby). Kolumny `signal_*` w `transactions.csv` powtarzają się dla każdej transakcji tego samego sygnału. Aby policzyć je samodzielnie, deduplikuj po `signal_id`.
4. W `summary.csv` wartości o poziomie `signal` są już liczone po unikalnych sygnałach grupy, a o poziomie `transaction` po transakcjach.
5. Wartości w PLN zakładają depozyt 100 zł i dźwignię 30 (wzór: 100 * 30 * saldo / cena sygnału). Salda są w punktach ceny instrumentu, więc sumowanie sald różnych instrumentów nie ma sensu; do porównań między instrumentami użyj wartości w PLN.
6. `transaction_saldo` i `transaction_100zl_deal` są puste, dopóki transakcja nie zostanie zamknięta (`transaction_status` = `closed`).
7. Do każdej transakcji dołączona jest najnowsza wersja decyzji AI; kolumny `ai_*` są puste, gdy decyzji brak.
8. Grupa o nazwie `{MISSING_GROUP_LABEL}` oznacza brak wartości wymiaru grupowania w danych.
"""


@dataclass(frozen=True)
class ExtraCsvTable:
    """Dodatkowy plik CSV dołączany do paczki (np. warianty TP/SL).

    :param name: Nazwa pliku w archiwum.
    :param header: Nagłówek kolumn.
    :param rows: Funkcja zwracająca strumień wierszy dla kursora i filtrów.
    """

    name: str
    header: list[str]
    rows: Callable[[Any, FilteredSelection], Iterator[list[str]]]


def build_llm_export_archive(
    cursor: Any,
    selection: FilteredSelection,
    context: ReportContext,
    summaries: list[GroupSummary],
    include_reasons: bool,
    extra_tables: Sequence[ExtraCsvTable] = (),
    extra_description_rows: Iterable[list[str]] = (),
    extra_readme: str = "",
) -> bytes:
    """Buduje archiwum ZIP z surowymi danymi, statystykami i opisem.

    :param cursor: Aktywny kursor MySQL (ta sama migawka co agregacje).
    :param selection: Warunki filtrowania wybrane przez użytkownika.
    :param context: Konfiguracja raportu.
    :param summaries: Podsumowania policzone przez agregator (poziomy 0..N).
    :param include_reasons: Czy dołączyć uzasadnienia decyzji AI.
    :param extra_tables: Dodatkowe pliki CSV (np. warianty TP/SL).
    :param extra_description_rows: Wiersze słownika kolumn dla dodatkowych plików.
    :param extra_readme: Dodatkowa sekcja README opisująca dodatkowe pliki.
    :return: Zawartość pliku ZIP.
    :raises ExportTooLargeError: Gdy liczba transakcji przekracza limit eksportu.
    """
    overall = next(item for item in summaries if not item.keys)
    if overall.transaction_count > MAX_RAW_EXPORT_ROWS:
        raise ExportTooLargeError(
            f"Eksport zawiera {overall.transaction_count} transakcji; "
            f"limit to {MAX_RAW_EXPORT_ROWS}. Zawęź filtry lub zakres dat."
        )
    raw_columns = selected_raw_columns(include_reasons)
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w", zipfile.ZIP_DEFLATED) as archive:
        readme = _build_readme(
            context, raw_columns,
            overall.transaction_count, overall.signal_count,
        )
        archive.writestr(
            "README.md",
            (readme + ("\n" + extra_readme if extra_readme else "")).encode("utf-8"),
        )
        _write_csv(
            archive, "transactions.csv", [c.name for c in raw_columns],
            (
                [format_csv_value(value) for value in row]
                for row in iterate_raw_rows(cursor, selection, raw_columns)
            ),
        )
        summary_header = list(context.group_keys) + [
            name for name, _type, _description in SUMMARY_FIXED_COLUMNS
        ]
        _write_csv(
            archive, "summary.csv", summary_header,
            _summary_rows(summaries, context),
        )
        for table in extra_tables:
            _write_csv(archive, table.name, table.header, table.rows(cursor, selection))
        _write_csv(
            archive, "columns.csv",
            ["file", "column", "type", "data_level", "description"],
            itertools.chain(
                _columns_description_rows(raw_columns, context),
                extra_description_rows,
            ),
        )
    return buffer.getvalue()

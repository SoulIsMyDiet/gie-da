"""Pliki CSV z wariantami TP/SL dla paczki LLM (format długi: wiersz = transakcja × wariant)."""

# Backend
from __future__ import annotations

from typing import Any, Iterator

from transaction_report_aggregator import FilteredSelection
from transaction_report_llm_export import FETCH_BATCH_SIZE, format_csv_value
from transaction_variant_definitions import (
    ALL_VARIANT_KEYS,
    ORIGINAL_VARIANT,
    VARIANT_LABELS,
)

# Wiersze pomocnicze: każda transakcja jest powielana dla 5 wariantów (oryginał + 4).
_VARIANT_KEYS_SUBQUERY = " UNION ALL ".join(
    f"SELECT '{key}' AS variant_type" for key in ALL_VARIANT_KEYS
)

_IS_ORIGINAL = f"(vk.variant_type = '{ORIGINAL_VARIANT}')"


def _pick(original_expression: str, variant_expression: str) -> str:
    """Wybiera wartość z oryginału albo z wiersza wariantu zależnie od wiersza."""
    return (
        f"CASE WHEN {_IS_ORIGINAL} THEN {original_expression} "
        f"ELSE {variant_expression} END"
    )


# Kolumny pliku transaction_variants.csv: (nazwa, wyrażenie SQL, typ, opis).
VARIANT_COLUMNS: tuple[tuple[str, str, str, str], ...] = (
    ("transaction_id", "t.id", "integer",
     "ID oryginalnej transakcji; łączy 5 wierszy tego samego sygnału. Wariant NIE jest osobnym sygnałem."),
    ("signal_id", "s.id", "integer", "ID sygnału (liczba oryginalnych sygnałów = unikalne signal_id)."),
    ("signal_datetime", "s.`datetime`", "datetime", "Czas sygnału (ISO 8601)."),
    ("product", "s.product", "text", "Instrument."),
    ("algorithm_name", "s.algorithm_name", "text", "Algorytm, który wygenerował sygnał."),
    ("direction", "t.ai_decision_status", "text", "Kierunek transakcji: long lub short (taki sam dla wszystkich wariantów)."),
    ("variant_type", "vk.variant_type", "text", "original, safe, moderate_tp, moderate_sl lub risky."),
    ("is_original", f"CASE WHEN {_IS_ORIGINAL} THEN 1 ELSE 0 END", "boolean", "1 dla oryginalnej transakcji, 0 dla wariantu alternatywnego."),
    ("tp_change_percent", _pick("0", "v.tp_change_percent"), "decimal", "Zmiana odległości TP od wejścia w procentach (0 dla oryginału)."),
    ("sl_change_percent", _pick("0", "v.sl_change_percent"), "decimal", "Zmiana odległości SL od wejścia w procentach (0 dla oryginału)."),
    ("entry_price", "t.open_price", "decimal", "Cena wejścia (niezmienna we wszystkich wariantach)."),
    ("take_profit_price", _pick("t.take_profit_price", "v.take_profit_price"), "decimal", "Cena take profit wariantu."),
    ("stop_loss_price", _pick("t.stop_loss_price", "v.stop_loss_price"), "decimal", "Cena stop loss wariantu."),
    ("take_profit_distance", _pick("ABS(t.take_profit_price - t.open_price)", "ABS(v.take_profit_price - t.open_price)"), "decimal", "Odległość TP od wejścia (punkty ceny)."),
    ("stop_loss_distance", _pick("ABS(t.stop_loss_price - t.open_price)", "ABS(v.stop_loss_price - t.open_price)"), "decimal", "Odległość SL od wejścia (punkty ceny)."),
    ("simulation_status", _pick("t.transaction_status", "COALESCE(v.simulation_status, 'no_data')"), "text", "awaiting, in progress, closed, canceled, no_data (brak danych/wyniku) lub error. no_data NIE jest zerem."),
    ("status_reason", _pick("NULL", "v.status_reason"), "text", "Przyczyna braku wyniku (np. candle_gap, no_candles, invalid_levels)."),
    ("exit_reason", _pick("CASE WHEN t.transaction_status = 'closed' THEN CASE WHEN t.transaction_saldo > 0 THEN 'take_profit' WHEN t.transaction_saldo < 0 THEN 'stop_loss' END END", "v.exit_reason"), "text", "take_profit lub stop_loss; dla oryginału wnioskowane ze znaku salda."),
    ("same_candle_conflict", _pick("NULL", "v.same_candle_conflict"), "boolean", "1, gdy jedna świeca M1 objęła TP i SL (przyjęto SL, jak w oryginalnych regułach)."),
    ("time_from_open_to_close", _pick("t.time_from_open_to_close", "v.time_from_open_to_close"), "integer", "Czas od otwarcia do zamknięcia (minuty); puste, gdy niezamknięta."),
    ("transaction_saldo", _pick("t.transaction_saldo", "v.transaction_saldo"), "decimal", "Wynik w punktach ceny; puste, gdy brak rozstrzygnięcia."),
    ("transaction_100zl_deal", _pick("t.transaction_100zl_deal", "v.transaction_100zl_deal"), "decimal", "Wynik w PLN (depozyt 100 zł, dźwignia 30); puste, gdy brak rozstrzygnięcia."),
    ("original_transaction_100zl_deal", "t.transaction_100zl_deal", "decimal", "Wynik oryginalnej transakcji w PLN (do porównań wewnątrz transakcji)."),
    ("deal_delta_vs_original", _pick("0", "v.transaction_100zl_deal - t.transaction_100zl_deal"), "decimal", "Różnica wyniku w PLN względem oryginału; puste, gdy któregoś z wyników brak."),
    ("closed_at_utc", _pick("t.closed_at_utc", "v.closed_at_utc"), "datetime", "Moment zamknięcia (UTC)."),
    ("rules_version", _pick("NULL", "v.rules_version"), "integer", "Wersja reguł symulacji użyta do wyliczenia wariantu."),
    ("calculated_at_utc", _pick("NULL", "v.calculated_at_utc"), "datetime", "Kiedy policzono wariant (UTC)."),
)

# Kolumny pliku variant_summary.csv: (nazwa, opis).
SUMMARY_COLUMNS: tuple[tuple[str, str], ...] = (
    ("variant_type", "Wariant."),
    ("algorithm_name", "Algorytm; puste = wszystkie algorytmy."),
    ("product", "Instrument; puste = wszystkie instrumenty."),
    ("transaction_count", "Liczba transakcji (oryginalnych sygnałów) w grupie; ta sama dla każdego wariantu."),
    ("resolved_count", "Liczba transakcji z wynikiem (status closed)."),
    ("unresolved_count", "Liczba transakcji bez wyniku (w toku, brak danych lub błąd); to nie są zera."),
    ("profit_count", "Liczba transakcji z wynikiem > 0."),
    ("loss_count", "Liczba transakcji z wynikiem < 0."),
    ("zero_count", "Liczba transakcji z wynikiem = 0."),
    ("positive_percent", "Procent transakcji dodatnich wśród rozstrzygniętych; puste, gdy brak rozstrzygnięć."),
    ("sum_deal_pln", "Suma wyników w PLN (tylko rozstrzygnięte)."),
    ("average_deal_pln", "Średni wynik w PLN (tylko rozstrzygnięte)."),
    ("average_saldo", "Średnie saldo w punktach ceny (tylko rozstrzygnięte)."),
    ("average_tp_distance", "Średnia odległość TP od wejścia."),
    ("average_sl_distance", "Średnia odległość SL od wejścia."),
)


def _expanded_sql(selection: FilteredSelection) -> str:
    """Buduje zapytanie zwracające 5 wierszy (oryginał + 4 warianty) na transakcję."""
    select_list = ", ".join(
        f"{expression} AS {name}" for name, expression, _type, _desc in VARIANT_COLUMNS
    )
    return (
        f"SELECT {select_list} {selection.from_clause} "
        f"CROSS JOIN ({_VARIANT_KEYS_SUBQUERY}) AS vk "
        "LEFT JOIN transaction_variants AS v "
        "ON v.transaction_id = t.id AND v.variant_type = vk.variant_type "
        f"{selection.where_clause}"
    )


def iterate_variant_rows(cursor: Any, selection: FilteredSelection) -> Iterator[list[str]]:
    """Strumieniowo pobiera wiersze transaction_variants.csv.

    Args:
        cursor: Aktywny kursor MySQL.
        selection: Filtry; wyznaczają zbiór oryginalnych transakcji.

    Returns:
        Iterator sformatowanych wierszy w kolejności czasu sygnału.
    """
    cursor.execute(
        f"SELECT * FROM ({_expanded_sql(selection)}) AS expanded "
        "ORDER BY signal_datetime, signal_id, transaction_id, "
        "FIELD(variant_type, " + ", ".join(f"'{key}'" for key in ALL_VARIANT_KEYS) + ")",
        selection.values,
    )
    while True:
        batch = cursor.fetchmany(FETCH_BATCH_SIZE)
        if not batch:
            return
        for row in batch:
            yield [format_csv_value(value) for value in row]


def iterate_variant_summary_rows(
    cursor: Any, selection: FilteredSelection
) -> Iterator[list[str]]:
    """Zwraca wiersze variant_summary.csv: wariant × algorytm × instrument (z sumami).

    Args:
        cursor: Aktywny kursor MySQL.
        selection: Filtry; wyznaczają zbiór oryginalnych transakcji.

    Returns:
        Iterator sformatowanych wierszy; puste algorytm/instrument oznaczają sumę.
    """
    expanded = _expanded_sql(selection)
    levels = (
        ("'' AS algorithm_name, '' AS product", "variant_type"),
        ("algorithm_name, '' AS product", "variant_type, algorithm_name"),
        ("'' AS algorithm_name, product", "variant_type, product"),
        ("algorithm_name, product", "variant_type, algorithm_name, product"),
    )
    resolved = "simulation_status = 'closed' AND transaction_100zl_deal IS NOT NULL"
    for group_select, group_by in levels:
        cursor.execute(
            f"SELECT variant_type, {group_select}, COUNT(*), "
            f"SUM(CASE WHEN {resolved} THEN 1 ELSE 0 END), "
            f"SUM(CASE WHEN {resolved} THEN 0 ELSE 1 END), "
            f"SUM(CASE WHEN {resolved} AND transaction_100zl_deal > 0 THEN 1 ELSE 0 END), "
            f"SUM(CASE WHEN {resolved} AND transaction_100zl_deal < 0 THEN 1 ELSE 0 END), "
            f"SUM(CASE WHEN {resolved} AND transaction_100zl_deal = 0 THEN 1 ELSE 0 END), "
            f"SUM(CASE WHEN {resolved} THEN transaction_100zl_deal END), "
            f"AVG(CASE WHEN {resolved} THEN transaction_100zl_deal END), "
            f"AVG(CASE WHEN {resolved} THEN transaction_saldo END), "
            "AVG(take_profit_distance), AVG(stop_loss_distance) "
            f"FROM ({expanded}) AS expanded GROUP BY {group_by} "
            f"ORDER BY FIELD(variant_type, "
            + ", ".join(f"'{key}'" for key in ALL_VARIANT_KEYS)
            + "), algorithm_name, product",
            selection.values,
        )
        for row in cursor.fetchall():
            (variant, algorithm, product, total, resolved_count, unresolved,
             profit, loss, zero, deal_sum, deal_avg, saldo_avg, tp_avg, sl_avg) = row
            positive_percent = (
                f"{int(profit) * 100 / int(resolved_count):.2f}"
                if resolved_count and int(resolved_count) else ""
            )
            yield [
                variant, algorithm or "", product or "", str(total),
                str(int(resolved_count or 0)), str(int(unresolved or 0)),
                str(int(profit or 0)), str(int(loss or 0)), str(int(zero or 0)),
                positive_percent, format_csv_value(deal_sum),
                format_csv_value(deal_avg), format_csv_value(saldo_avg),
                format_csv_value(tp_avg), format_csv_value(sl_avg),
            ]


def variant_description_rows() -> Iterator[list[str]]:
    """Wiersze słownika kolumn (columns.csv) dla plików wariantów."""
    for name, _expression, data_type, description in VARIANT_COLUMNS:
        yield ["transaction_variants.csv", name, data_type, "variant", description]
    for name, description in SUMMARY_COLUMNS:
        yield ["variant_summary.csv", name, "text", "summary", description]


VARIANT_README_SECTION = "\n".join(
    [
        "## Warianty TP/SL",
        "- `transaction_variants.csv` - format długi: 5 wierszy na transakcję (oryginał + 4 warianty), "
        "łączone po `transaction_id`. Pozwala porównać warianty tej samej transakcji oraz wpływ zmian TP/SL "
        "na wynik w podziale na algorytmy i instrumenty.",
        "- `variant_summary.csv` - gotowe zestawienie wariant × algorytm × instrument "
        "(puste pola algorytmu/instrumentu oznaczają sumę).",
        "- Warianty zmieniają WYŁĄCZNIE odległość TP/SL od ceny wejścia (safe: TP −10%, SL −10%; "
        "moderate_tp: TP +15%; moderate_sl: SL +15%; risky: TP +10%, SL +10%). "
        "Cena wejścia, instrument i kierunek są niezmienne; wszystkie warianty używają tych samych świec i reguł symulacji.",
        "- Wariant NIE jest osobnym sygnałem. Liczbę oryginalnych sygnałów licz po unikalnych `signal_id` "
        "(lub wierszach `transactions.csv`), nigdy po wierszach `transaction_variants.csv`.",
        "- `simulation_status` = `no_data`/`error` oznacza brak wiarygodnego wyniku (np. luka w świecach); "
        "wynik pozostaje pusty i nie zastępuje się go zerem ani wynikiem oryginału.",
        "- Jeśli jedna świeca M1 obejmuje jednocześnie TP i SL, przyjęto SL (jak w oryginalnych regułach; "
        "kolejność ruchu wewnątrz świecy jest nieznana) - patrz `same_candle_conflict`.",
        "- Filtry eksportu wyznaczają zbiór oryginalnych transakcji; warianty dotyczą dokładnie tego samego zbioru.",
        "",
    ]
)

__all__ = [
    "VARIANT_LABELS",
    "VARIANT_COLUMNS",
    "SUMMARY_COLUMNS",
    "iterate_variant_rows",
    "iterate_variant_summary_rows",
    "variant_description_rows",
    "VARIANT_README_SECTION",
]

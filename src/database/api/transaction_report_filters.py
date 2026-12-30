"""Wspólna logika filtrowania transakcji używana przez tabelę i eksporty."""

# Backend
from __future__ import annotations

from datetime import time
from typing import Any, Callable

from prompt_versioning import NO_PROMPT_VERSION_FILTER_VALUE, PromptVersion
from transaction_start_time import (
    DAX40_SIGNAL_PRODUCT_NAMES,
    LEGACY_DAX40_SIGNAL_MAX_ID,
)
from transaction_reason_symbols import (
    LEGACY_REASON_FILTER_VALUE,
    SYMBOLIC_REASON_MIN_PROMPT_MAJOR,
    SYMBOLIC_REASON_MIN_PROMPT_MINOR,
    build_reason_symbol_pattern,
)

# Backend: wspólne złączenia tabel; ostatnia wersja decyzji AI na transakcję.
TRANSACTION_REPORT_FROM_CLAUSE = """
            FROM signals AS s
            JOIN `transactions` AS t ON t.signal_id = s.id
            LEFT JOIN signal_potention AS p ON p.signal_id = s.id
            LEFT JOIN (
                SELECT current_decision.*
                FROM ai_decisions AS current_decision
                JOIN (
                    SELECT transaction_id, MAX(`version`) AS latest_version
                    FROM ai_decisions
                    GROUP BY transaction_id
                ) AS latest
                    ON latest.transaction_id = current_decision.transaction_id
                    AND latest.latest_version = current_decision.`version`
            ) AS ad ON ad.transaction_id = t.id
            LEFT JOIN verification_prompt_versions AS pv
                ON pv.id = ad.prompt_version_id
        """


def build_date_conditions(
    start_date: Any, end_exclusive: Any, include_pending_results: bool
) -> tuple[list[str], list[Any]]:
    """Buduje warunki zakresu dat i pomijania rekordów bez wyliczonej wartości.

    :param start_date: Początek zakresu (włącznie).
    :param end_exclusive: Koniec zakresu (wyłącznie).
    :param include_pending_results: Gdy False, pomija sygnały bez wartości 20 min.
    :return: Lista warunków SQL i odpowiadające im wartości.
    """
    conditions = ["s.`datetime` >= %s", "s.`datetime` < %s"]
    values: list[Any] = [start_date, end_exclusive]
    if not include_pending_results:
        # Wartość 20 min jest zapisywana jednorazowo po dojrzeniu okna sygnału;
        # do tego czasu kolumna pozostaje NULL (rekord "w toku").
        conditions.append("p.`100zl_deal_20` IS NOT NULL")
    return conditions, values


def validate_time_range(start_time: time | None, end_time: time | None) -> None:
    """Odrzuca zakres, w którym początkowa godzina jest późniejsza od końcowej.

    :param start_time: Opcjonalna dolna granica czasu lokalnego.
    :param end_time: Opcjonalna górna granica czasu lokalnego.
    :raises ValueError: Gdy czas ma strefę czasową albo zakres jest odwrócony.
    """
    if any(
        selected_time is not None and selected_time.tzinfo is not None
        for selected_time in (start_time, end_time)
    ):
        raise ValueError(
            "Godziny muszą być podane jako lokalny czas bez strefy czasowej."
        )
    if (
        start_time is not None
        and end_time is not None
        and start_time > end_time
    ):
        raise ValueError(
            "Godzina początkowa nie może być późniejsza niż godzina końcowa."
        )


def build_time_conditions(
    start_time: time | None, end_time: time | None
) -> tuple[list[str], list[time]]:
    """Buduje inkluzywne warunki czasu sygnału zapisane w polu s.datetime.

    :param start_time: Opcjonalna dolna granica czasu lokalnego dla każdego dnia.
    :param end_time: Opcjonalna górna granica czasu lokalnego dla każdego dnia.
    :return: Warunki SQL i wartości, które należy przekazać jako parametry.
    :raises ValueError: Gdy czas ma strefę czasową albo zakres jest odwrócony.
    """
    validate_time_range(start_time, end_time)
    if (
        start_time is not None
        and end_time is not None
        and start_time == end_time
    ):
        # Równe godziny są ustawieniem wyłączającym filtr, a nie pustym zakresem.
        return [], []

    conditions: list[str] = []
    values: list[time] = []
    if start_time is not None:
        conditions.append("TIME(s.`datetime`) >= %s")
        values.append(start_time)
    if end_time is not None:
        conditions.append("TIME(s.`datetime`) <= %s")
        values.append(end_time)
    return conditions, values


# Backend
# Dawna wartość "Nowe" z zapisanych filtrów: wszystkie sygnały po Legacy.
SIGNAL_ERA_HIDDEN_VALUES = frozenset({"new"})


def _build_signal_era_condition(
    selected_eras: set[str], legacy_signal_max_id: int
) -> tuple[str, list[Any]]:
    """Buduje warunek dla zaznaczonych pozycji przycisku Legacy.

    Pozycje IBKR i cTrader rozróżniają brokera świec, na których policzono
    sygnał (``signals.candle_source``). Zaznaczone pozycje łączą się jako "lub".

    Args:
        selected_eras: Sprawdzone wartości filtra.
        legacy_signal_max_id: Ostatnie ID sygnału z epoki Legacy.

    Returns:
        Warunek SQL i jego wartości; pusty warunek oznacza "wszystko".
    """
    all_new = "new" in selected_eras or {"ibkr", "ctrader"} <= selected_eras
    if all_new and "legacy" in selected_eras:
        return "", []

    conditions: list[str] = []
    values: list[Any] = []
    if all_new:
        conditions.append("s.id > %s")
        values.append(legacy_signal_max_id)
    elif "ibkr" in selected_eras:
        conditions.append("(s.id > %s AND s.candle_source = 'IBKR')")
        values.append(legacy_signal_max_id)
    elif "ctrader" in selected_eras:
        conditions.append("s.candle_source = 'CTRADER'")
    if "legacy" in selected_eras:
        conditions.append("s.id <= %s")
        values.append(legacy_signal_max_id)
    if "old_dax40" in selected_eras:
        product_placeholders = ", ".join(
            ["%s"] * len(DAX40_SIGNAL_PRODUCT_NAMES)
        )
        conditions.append(
            "(s.product IN (" + product_placeholders + ") AND s.id <= %s)"
        )
        values.extend(DAX40_SIGNAL_PRODUCT_NAMES)
        values.append(LEGACY_DAX40_SIGNAL_MAX_ID)
    if not conditions:
        return "", []
    return "(" + " OR ".join(conditions) + ")", values


def build_transaction_filter_conditions(
    filters: dict[str, list[str]],
    *,
    column_definitions: dict[str, dict[str, Any]],
    static_options: dict[str, list[tuple[str, str]]],
    expression_for: Callable[[str, dict[str, Any]], str],
    legacy_signal_max_id: int,
    reason_symbols: set[str] | None = None,
) -> tuple[list[str], list[Any]]:
    """Zamienia filtry użytkownika na warunki SQL z parametrami.

    :param filters: Wybrane wartości filtrów według klucza kolumny.
    :param column_definitions: Definicje kolumn (wyrażenie i typ filtra).
    :param static_options: Dozwolone wartości filtrów o stałej liście.
    :param expression_for: Funkcja zwracająca wyrażenie SQL kolumny.
    :param legacy_signal_max_id: Ostatnie ID sygnału uznawanego za legacy.
    :param reason_symbols: Dozwolone symbole pobrane z tabeli słownikowej.
    :return: Lista warunków SQL i odpowiadające im wartości.
    :raises ValueError: Gdy filtr zawiera nieprawidłową wartość lub zakres.
    """
    conditions: list[str] = []
    query_values: list[Any] = []

    for column_name, selected_values in filters.items():
        if not selected_values:
            continue
        if column_name == "verification_prompt_version":
            # Backend: filtr po wersji faktycznie użytej w ostatniej decyzji AI.
            version_conditions = []
            for selected_value in selected_values:
                if selected_value == NO_PROMPT_VERSION_FILTER_VALUE:
                    version_conditions.append("pv.id IS NULL")
                    continue
                try:
                    parsed_version = PromptVersion.parse(selected_value)
                except ValueError as error:
                    raise ValueError(
                        "Nieprawidłowa wartość filtra: "
                        "verification_prompt_version."
                    ) from error
                version_conditions.append(
                    "(pv.major_version = %s AND pv.minor_version = %s)"
                )
                query_values.extend(
                    (parsed_version.major, parsed_version.minor)
                )
            if version_conditions:
                conditions.append("(" + " OR ".join(version_conditions) + ")")
            continue
        if column_name == "signal_era":
            selected_eras = set(selected_values)
            allowed_eras = {
                value for value, _label in static_options["signal_era"]
            } | SIGNAL_ERA_HIDDEN_VALUES
            if not selected_eras.issubset(allowed_eras):
                raise ValueError("Nieprawidłowa wartość filtra: signal_era.")
            era_condition, era_values = _build_signal_era_condition(
                selected_eras, legacy_signal_max_id
            )
            if era_condition:
                conditions.append(era_condition)
                query_values.extend(era_values)
            continue
        if column_name == "ai_decision_reason_msg":
            selected_symbols = [
                value
                for value in selected_values
                if value != LEGACY_REASON_FILTER_VALUE
            ]
            allowed_symbols = reason_symbols or set()
            if not set(selected_symbols).issubset(allowed_symbols):
                raise ValueError(
                    "Filtr zawiera symbol uzasadnienia, którego nie ma "
                    "w tabeli verification_reason_symbols."
                )

            reason_conditions = []
            if selected_symbols:
                selected_symbol_pattern = build_reason_symbol_pattern(
                    selected_symbols
                )
                reason_conditions.append(
                    "("
                    "(pv.major_version > %s OR "
                    "(pv.major_version = %s AND "
                    "pv.minor_version >= %s)) "
                    "AND REGEXP_LIKE("
                    "ad.ai_decision_reason_msg, %s, 'c')"
                    ")"
                )
                query_values.extend(
                    (
                        SYMBOLIC_REASON_MIN_PROMPT_MAJOR,
                        SYMBOLIC_REASON_MIN_PROMPT_MAJOR,
                        SYMBOLIC_REASON_MIN_PROMPT_MINOR,
                        selected_symbol_pattern,
                    )
                )
            if LEGACY_REASON_FILTER_VALUE in selected_values:
                reason_symbol_pattern = build_reason_symbol_pattern(
                    allowed_symbols
                )
                reason_conditions.append(
                    "("
                    "ad.ai_decision_reason_msg IS NOT NULL "
                    "AND TRIM(ad.ai_decision_reason_msg) <> '' "
                    "AND NOT REGEXP_LIKE("
                    "ad.ai_decision_reason_msg, %s, 'c') "
                    "AND pv.id IS NOT NULL "
                    "AND (pv.major_version < %s OR "
                    "(pv.major_version = %s AND pv.minor_version < %s))"
                    ")"
                )
                query_values.extend(
                    (
                        reason_symbol_pattern,
                        SYMBOLIC_REASON_MIN_PROMPT_MAJOR,
                        SYMBOLIC_REASON_MIN_PROMPT_MAJOR,
                        SYMBOLIC_REASON_MIN_PROMPT_MINOR,
                    )
                )
            if not reason_conditions:
                raise ValueError("Filtr zawiera nieobsługiwane uzasadnienie AI.")
            conditions.append("(" + " OR ".join(reason_conditions) + ")")
            continue
        definition = column_definitions[column_name]
        expression = expression_for(column_name, definition)
        filter_type = definition["filter"]
        allowed_options = static_options.get(column_name)
        if allowed_options is not None:
            allowed_values = {value for value, _label in allowed_options}
            if any(value not in allowed_values for value in selected_values):
                raise ValueError(
                    f"Nieprawidłowa wartość filtra: {column_name}."
                )

        if filter_type == "exact":
            placeholders = ", ".join(["%s"] * len(selected_values))
            conditions.append(f"{expression} IN ({placeholders})")
            query_values.extend(selected_values)
        elif filter_type == "sign":
            sign_conditions = []
            if "positive" in selected_values:
                sign_conditions.append(f"{expression} >= 0")
            if "negative" in selected_values:
                sign_conditions.append(f"{expression} < 0")
            if sign_conditions:
                conditions.append("(" + " OR ".join(sign_conditions) + ")")
        elif filter_type == "range":
            range_conditions = []
            for selected_value in selected_values:
                if selected_value == "21+":
                    range_conditions.append(f"{expression} >= %s")
                    query_values.append(21)
                elif selected_value == "0":
                    range_conditions.append(f"{expression} = %s")
                    query_values.append(0)
                else:
                    try:
                        lower_bound, upper_bound = (
                            int(bound)
                            for bound in selected_value.split("-", 1)
                        )
                    except (TypeError, ValueError) as error:
                        raise ValueError(
                            f"Nieprawidłowy zakres filtra: {column_name}."
                        ) from error
                    range_conditions.append(f"{expression} BETWEEN %s AND %s")
                    query_values.extend((lower_bound, upper_bound))
            if range_conditions:
                conditions.append("(" + " OR ".join(range_conditions) + ")")

    return conditions, query_values

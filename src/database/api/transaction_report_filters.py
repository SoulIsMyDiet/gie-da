"""Wspólna logika filtrowania transakcji używana przez tabelę i eksporty."""

# Backend
from __future__ import annotations

from typing import Any, Callable

from prompt_versioning import NO_PROMPT_VERSION_FILTER_VALUE, PromptVersion
from transaction_start_time import (
    DAX40_SIGNAL_PRODUCT_NAMES,
    LEGACY_DAX40_SIGNAL_MAX_ID,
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


def build_transaction_filter_conditions(
    filters: dict[str, list[str]],
    *,
    column_definitions: dict[str, dict[str, Any]],
    static_options: dict[str, list[tuple[str, str]]],
    expression_for: Callable[[str, dict[str, Any]], str],
    legacy_signal_max_id: int,
) -> tuple[list[str], list[Any]]:
    """Zamienia filtry użytkownika na warunki SQL z parametrami.

    :param filters: Wybrane wartości filtrów według klucza kolumny.
    :param column_definitions: Definicje kolumn (wyrażenie i typ filtra).
    :param static_options: Dozwolone wartości filtrów o stałej liście.
    :param expression_for: Funkcja zwracająca wyrażenie SQL kolumny.
    :param legacy_signal_max_id: Ostatnie ID sygnału uznawanego za legacy.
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
            }
            if not selected_eras.issubset(allowed_eras):
                raise ValueError("Nieprawidłowa wartość filtra: signal_era.")
            if not {"new", "legacy"}.issubset(selected_eras):
                era_conditions = []
                if "new" in selected_eras:
                    era_conditions.append("s.id > %s")
                    query_values.append(legacy_signal_max_id)
                if "legacy" in selected_eras:
                    era_conditions.append("s.id <= %s")
                    query_values.append(legacy_signal_max_id)
                if "old_dax40" in selected_eras:
                    product_placeholders = ", ".join(
                        ["%s"] * len(DAX40_SIGNAL_PRODUCT_NAMES)
                    )
                    era_conditions.append(
                        "(s.product IN ("
                        + product_placeholders
                        + ") AND s.id <= %s)"
                    )
                    query_values.extend(DAX40_SIGNAL_PRODUCT_NAMES)
                    query_values.append(LEGACY_DAX40_SIGNAL_MAX_ID)
                if era_conditions:
                    conditions.append("(" + " OR ".join(era_conditions) + ")")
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

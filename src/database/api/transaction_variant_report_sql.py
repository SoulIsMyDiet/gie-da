"""Budowa klauzuli FROM raportu transakcji dla wybranego wariantu TP/SL."""

# Backend
from __future__ import annotations

from transaction_report_filters import TRANSACTION_REPORT_FROM_CLAUSE
from transaction_variant_definitions import ORIGINAL_VARIANT, validate_variant_key

# Kolumny niezależne od TP/SL: zawsze pochodzą z oryginalnej transakcji.
_ORIGINAL_COLUMNS = (
    "base.id",
    "base.signal_id",
    "base.verifier_id",
    "base.`mode`",
    "base.ai_decision_status",
    "base.open_price",
    "base.true_spread",
    "base.time_to_open",
    "base.signal_close_utc",
    "base.calculation_start_utc",
    "base.opened_at_utc",
)

# Kolumny zależne od TP/SL: pochodzą wyłącznie z wiersza wariantu.
# Brak wiersza wariantu daje NULL / "no_data", nigdy wartość oryginału.
_VARIANT_COLUMNS = (
    "v.stop_loss_price AS stop_loss_price",
    "v.take_profit_price AS take_profit_price",
    "COALESCE(v.simulation_status, 'no_data') AS transaction_status",
    "v.transaction_saldo AS transaction_saldo",
    "v.transaction_100zl_deal AS transaction_100zl_deal",
    "v.time_from_open_to_close AS time_from_open_to_close",
    "v.closed_at_utc AS closed_at_utc",
)

_ORIGINAL_TABLE_REFERENCE = "JOIN `transactions` AS t ON t.signal_id = s.id"


def build_report_from_clause(variant_key: str) -> str:
    """Zwraca klauzulę FROM raportu dla wybranego wariantu.

    Dla wariantu oryginalnego zwraca dotychczasową klauzulę bez zmian. Dla
    pozostałych podmienia alias `t` na tabelę pochodną: dane niezależne od
    TP/SL biorą się z `transactions`, a wartości zależne od TP/SL z
    `transaction_variants`. Dzięki temu filtry, sortowanie, paginacja i
    podsumowania działają bez zmian.

    Args:
        variant_key: Klucz wariantu (oryginalny lub alternatywny).

    Returns:
        Fragment SQL zaczynający się od FROM.

    Raises:
        ValueError: Gdy klucz wariantu jest nieznany (ochrona przed wstrzyknięciem SQL).
    """
    key = validate_variant_key(variant_key)
    if key == ORIGINAL_VARIANT:
        return TRANSACTION_REPORT_FROM_CLAUSE
    columns = ", ".join(_ORIGINAL_COLUMNS + _VARIANT_COLUMNS)
    # Klucz przeszedł walidację względem stałej listy, więc bezpiecznie trafia do SQL.
    derived = (
        f"JOIN (SELECT {columns} FROM `transactions` AS base "
        "LEFT JOIN transaction_variants AS v ON v.transaction_id = base.id "
        f"AND v.variant_type = '{key}') AS t ON t.signal_id = s.id"
    )
    return TRANSACTION_REPORT_FROM_CLAUSE.replace(_ORIGINAL_TABLE_REFERENCE, derived)

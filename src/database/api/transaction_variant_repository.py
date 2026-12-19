"""Dostęp do tabeli transaction_variants (schemat, odczyt źródeł, zapis wyników)."""

# Backend
from __future__ import annotations

from datetime import datetime
from typing import Any, Sequence

from transaction_variant_definitions import (
    ALTERNATIVE_VARIANT_KEYS,
    SIMULATION_RULES_VERSION,
    VariantDefinition,
)
from transaction_variant_simulator import SourceTransaction, VariantResult

# Zapytanie wspólne dla wszystkich odczytów danych źródłowych transakcji.
_SOURCE_SELECT = """
    SELECT t.id, s.product, t.ai_decision_status, t.open_price,
           t.take_profit_price, t.stop_loss_price, t.true_spread, s.price,
           t.transaction_status,
           COALESCE(t.calculation_start_utc, t.signal_close_utc),
           t.opened_at_utc
    FROM `transactions` AS t
    JOIN signals AS s ON s.id = t.signal_id
"""


def ensure_schema(cursor: Any) -> None:
    """Tworzy tabelę wariantów (idempotentnie) powiązaną z tabelą transakcji.

    Args:
        cursor: Kursor MySQL; tabela `transactions` musi już istnieć.

    Raises:
        mysql.connector.Error: Gdy baza odrzuci polecenie.
    """
    cursor.execute(
        """
        CREATE TABLE IF NOT EXISTS transaction_variants (
            id BIGINT UNSIGNED NOT NULL AUTO_INCREMENT PRIMARY KEY,
            transaction_id BIGINT UNSIGNED NOT NULL,
            variant_type
                ENUM('safe', 'moderate_tp', 'moderate_sl', 'risky')
                NOT NULL,
            tp_change_percent DECIMAL(6, 2) NOT NULL,
            sl_change_percent DECIMAL(6, 2) NOT NULL,
            take_profit_price DECIMAL(20, 10) NULL,
            stop_loss_price DECIMAL(20, 10) NULL,
            simulation_status
                ENUM('awaiting', 'in progress', 'closed', 'canceled',
                     'no_data', 'error')
                NOT NULL,
            status_reason VARCHAR(255) NULL,
            exit_reason ENUM('take_profit', 'stop_loss') NULL,
            same_candle_conflict TINYINT(1) NOT NULL DEFAULT 0,
            time_from_open_to_close INT UNSIGNED NULL,
            transaction_saldo DECIMAL(20, 10) NULL,
            transaction_100zl_deal DECIMAL(20, 5) NULL,
            closed_at_utc DATETIME(6) NULL,
            rules_version SMALLINT UNSIGNED NOT NULL,
            calculated_at_utc DATETIME(6) NOT NULL,
            UNIQUE KEY uq_transaction_variants_transaction_type
                (transaction_id, variant_type),
            INDEX idx_transaction_variants_status
                (simulation_status, transaction_id),
            CONSTRAINT fk_transaction_variants_transaction
                FOREIGN KEY (transaction_id) REFERENCES `transactions`(id)
                ON DELETE CASCADE
        ) ENGINE=InnoDB
        """
    )


def _in_clause(values: Sequence[Any]) -> str:
    """Buduje listę znaków %s do klauzuli IN."""
    return ", ".join(["%s"] * len(values))


def _to_source(row: Sequence[Any]) -> SourceTransaction:
    """Zamienia wiersz z bazy na obiekt SourceTransaction."""
    return SourceTransaction(
        transaction_id=int(row[0]),
        product=row[1],
        direction=row[2],
        open_price=row[3],
        take_profit_price=row[4],
        stop_loss_price=row[5],
        true_spread=row[6],
        signal_price=row[7],
        status=row[8],
        signal_close_utc=row[9],
        opened_at_utc=row[10],
    )


def load_sources(cursor: Any, transaction_ids: Sequence[int]) -> list[SourceTransaction]:
    """Czyta dane źródłowe wskazanych transakcji (bez blokowania wierszy).

    Args:
        cursor: Kursor MySQL.
        transaction_ids: Identyfikatory transakcji.

    Returns:
        Lista transakcji uporządkowana po identyfikatorze.
    """
    if not transaction_ids:
        return []
    cursor.execute(
        f"{_SOURCE_SELECT} WHERE t.id IN ({_in_clause(transaction_ids)}) "
        "ORDER BY t.id",
        tuple(transaction_ids),
    )
    return [_to_source(row) for row in cursor.fetchall()]


def load_sources_with_open_variants(
    cursor: Any, symbols: Sequence[str]
) -> list[SourceTransaction]:
    """Czyta transakcje instrumentów, których warianty czekają na nowe świece.

    Args:
        cursor: Kursor MySQL.
        symbols: Symbole instrumentów, dla których zapisano świece.

    Returns:
        Transakcje z wariantem w statusie awaiting albo in progress.
    """
    if not symbols:
        return []
    cursor.execute(
        f"""
        {_SOURCE_SELECT}
        WHERE s.product IN ({_in_clause(symbols)})
            AND EXISTS (
                SELECT 1 FROM transaction_variants AS v
                WHERE v.transaction_id = t.id
                    AND v.simulation_status IN ('awaiting', 'in progress')
            )
        ORDER BY t.id
        """,
        tuple(symbols),
    )
    return [_to_source(row) for row in cursor.fetchall()]


def load_existing_variants(
    cursor: Any, transaction_ids: Sequence[int]
) -> dict[tuple[int, str], tuple[str, str | None]]:
    """Zwraca istniejące warianty jako {(id transakcji, typ): (status, przyczyna)}."""
    if not transaction_ids:
        return {}
    cursor.execute(
        f"""
        SELECT transaction_id, variant_type, simulation_status, status_reason
        FROM transaction_variants
        WHERE transaction_id IN ({_in_clause(transaction_ids)})
        """,
        tuple(transaction_ids),
    )
    return {
        (int(row[0]), row[1]): (row[2], row[3]) for row in cursor.fetchall()
    }


def load_missing_candle_times(
    cursor: Any, symbol: str, since_utc: datetime
) -> list[datetime]:
    """Czyta czasy świec oznaczonych jako brakujące (luki) od podanego czasu."""
    cursor.execute(
        """
        SELECT candle_datetime_utc
        FROM candle_gaps
        WHERE symbol = %s AND status = 'missing' AND candle_datetime_utc >= %s
        """,
        (symbol, since_utc),
    )
    return [row[0] for row in cursor.fetchall()]


def save_result(
    cursor: Any,
    transaction_id: int,
    variant: VariantDefinition,
    result: VariantResult,
    calculated_at_utc: datetime,
) -> None:
    """Zapisuje (lub aktualizuje) wynik wariantu; nigdy nie dotyka transakcji.

    Para (transaction_id, variant_type) jest unikalna, więc ponowny zapis
    aktualizuje ten sam rekord zamiast tworzyć duplikat.
    """
    cursor.execute(
        """
        INSERT INTO transaction_variants (
            transaction_id, variant_type, tp_change_percent, sl_change_percent,
            take_profit_price, stop_loss_price, simulation_status,
            status_reason, exit_reason, same_candle_conflict,
            time_from_open_to_close, transaction_saldo,
            transaction_100zl_deal, closed_at_utc, rules_version,
            calculated_at_utc
        ) VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
        ON DUPLICATE KEY UPDATE
            tp_change_percent = VALUES(tp_change_percent),
            sl_change_percent = VALUES(sl_change_percent),
            take_profit_price = VALUES(take_profit_price),
            stop_loss_price = VALUES(stop_loss_price),
            simulation_status = VALUES(simulation_status),
            status_reason = VALUES(status_reason),
            exit_reason = VALUES(exit_reason),
            same_candle_conflict = VALUES(same_candle_conflict),
            time_from_open_to_close = VALUES(time_from_open_to_close),
            transaction_saldo = VALUES(transaction_saldo),
            transaction_100zl_deal = VALUES(transaction_100zl_deal),
            closed_at_utc = VALUES(closed_at_utc),
            rules_version = VALUES(rules_version),
            calculated_at_utc = VALUES(calculated_at_utc)
        """,
        (
            transaction_id,
            variant.key,
            variant.tp_change_percent,
            variant.sl_change_percent,
            result.take_profit_price,
            result.stop_loss_price,
            result.simulation_status,
            result.status_reason,
            result.exit_reason,
            1 if result.same_candle_conflict else 0,
            result.time_from_open_to_close,
            result.transaction_saldo,
            result.transaction_100zl_deal,
            result.closed_at_utc,
            SIMULATION_RULES_VERSION,
            calculated_at_utc,
        ),
    )


def list_transaction_ids_needing_work(
    cursor: Any, after_id: int, limit: int, retry_failed: bool
) -> list[int]:
    """Zwraca kolejną porcję identyfikatorów transakcji do (do)liczenia wariantów.

    Args:
        cursor: Kursor MySQL.
        after_id: Zwracamy tylko identyfikatory większe od tej wartości.
        limit: Maksymalny rozmiar porcji.
        retry_failed: Czy dołączyć transakcje z wariantami error/candle_gap/no_candles.

    Returns:
        Identyfikatory rosnąco.
    """
    retry_condition = (
        """
        OR EXISTS (
            SELECT 1 FROM transaction_variants AS v
            WHERE v.transaction_id = t.id
                AND (
                    v.simulation_status = 'error'
                    OR (v.simulation_status = 'no_data'
                        AND v.status_reason IN ('candle_gap', 'no_candles'))
                )
        )
        """
        if retry_failed
        else ""
    )
    cursor.execute(
        f"""
        SELECT t.id
        FROM `transactions` AS t
        WHERE t.id > %s
            AND (
                (SELECT COUNT(*) FROM transaction_variants AS v
                 WHERE v.transaction_id = t.id) < %s
                OR EXISTS (
                    SELECT 1 FROM transaction_variants AS v
                    WHERE v.transaction_id = t.id
                        AND v.simulation_status IN ('awaiting', 'in progress')
                )
                {retry_condition}
            )
        ORDER BY t.id
        LIMIT %s
        """,
        (after_id, len(ALTERNATIVE_VARIANT_KEYS), limit),
    )
    return [int(row[0]) for row in cursor.fetchall()]

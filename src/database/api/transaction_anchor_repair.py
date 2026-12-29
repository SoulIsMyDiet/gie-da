"""Naprawa transakcji, których wejście liczono od otwarcia świecy sygnałowej.

Część algorytmów zapisywała w parametrach sygnału czas OTWARCIA świecy, więc
SL/TP sprawdzano także na cenach sprzed wejścia. Skrypt przesuwa czas wejścia
na zamknięcie świecy i przelicza transakcje, warianty TP/SL oraz potencjał.

Użycie (z katalogu z modułami API, zmienne MYSQL_* jak w aplikacji; przed
--execute zatrzymaj API i zrób kopię bazy):

    python transaction_anchor_repair.py            # próba: liczy i wycofuje
    python transaction_anchor_repair.py --execute  # liczy i zapisuje

Skrypt nie odpytuje AI. Ponowne uruchomienie nie znajduje już naprawionych
transakcji.
"""

# Backend
from __future__ import annotations

import argparse
import os
import sys
from datetime import datetime, timezone
from decimal import Decimal
from typing import Any, Sequence

import mysql.connector

import transaction_variant_repository as variant_repository
from signal_potential_calculator import SignalPotentialCalculator
from transaction_anchor_repair_report import (
    RepairReport,
    TransactionState,
    build_report,
    format_report,
)
from transaction_tracker import TransactionTracker
from transaction_variant_service import TransactionVariantService


def _placeholders(values: Sequence[Any]) -> str:
    """Buduje listę znaków %s do klauzuli IN."""
    return ", ".join(["%s"] * len(values))


def find_affected_transaction_ids(cursor: Any) -> list[int]:
    """Wyszukuje transakcje z czasem wejścia równym otwarciu świecy sygnału.

    Args:
        cursor: Kursor MySQL.

    Returns:
        Identyfikatory rosnąco; wiersze są blokowane do końca naprawy.
    """
    cursor.execute(
        """
        SELECT t.id
        FROM `transactions` AS t
        JOIN signals AS s ON s.id = t.signal_id
        WHERE t.calculation_start_utc IS NULL
            AND s.source_timestamp IS NOT NULL
            AND t.signal_close_utc =
                TIMESTAMPADD(SECOND, s.source_timestamp, '1970-01-01')
        ORDER BY t.id
        FOR UPDATE
        """
    )
    return [int(row[0]) for row in cursor.fetchall()]


def load_states(
    cursor: Any, transaction_ids: Sequence[int]
) -> dict[int, tuple[str, TransactionState]]:
    """Czyta instrument, status i saldo wskazanych transakcji.

    Args:
        cursor: Kursor MySQL.
        transaction_ids: Niepusta lista identyfikatorów.

    Returns:
        ``{id: (instrument, stan)}``.
    """
    cursor.execute(
        f"""
        SELECT t.id, s.product, t.transaction_status, t.transaction_saldo
        FROM `transactions` AS t
        JOIN signals AS s ON s.id = t.signal_id
        WHERE t.id IN ({_placeholders(transaction_ids)})
        """,
        tuple(transaction_ids),
    )
    return {
        int(row[0]): (
            row[1],
            TransactionState(
                row[2], None if row[3] is None else Decimal(str(row[3]))
            ),
        )
        for row in cursor.fetchall()
    }


def move_entry_to_candle_close(
    cursor: Any, transaction_ids: Sequence[int]
) -> None:
    """Przesuwa czas wejścia o minutę i zeruje wyniki (poza anulowanymi).

    Args:
        cursor: Kursor MySQL.
        transaction_ids: Niepusta lista identyfikatorów.
    """
    id_list = _placeholders(transaction_ids)
    cursor.execute(
        f"""
        UPDATE `transactions`
        SET signal_close_utc = TIMESTAMPADD(MINUTE, 1, signal_close_utc)
        WHERE id IN ({id_list})
        """,
        tuple(transaction_ids),
    )
    # Wejście po cenie sygnału otwiera pozycję od razu; inne czekają na cenę.
    cursor.execute(
        f"""
        UPDATE `transactions` AS t
        JOIN signals AS s ON s.id = t.signal_id
        SET t.transaction_status =
                IF(t.open_price = s.price, 'in progress', 'awaiting'),
            t.time_to_open = IF(t.open_price = s.price, 0, NULL),
            t.opened_at_utc =
                IF(t.open_price = s.price, t.signal_close_utc, NULL),
            t.closed_at_utc = NULL,
            t.time_from_open_to_close = NULL,
            t.transaction_saldo = NULL,
            t.transaction_100zl_deal = NULL
        WHERE t.id IN ({id_list})
            AND t.transaction_status != 'canceled'
        """,
        tuple(transaction_ids),
    )


def replay_transactions(cursor: Any, transaction_ids: Sequence[int]) -> None:
    """Odtwarza historię świec dla naprawianych transakcji.

    Args:
        cursor: Kursor MySQL.
        transaction_ids: Niepusta lista identyfikatorów.
    """
    cursor.execute(
        f"""
        SELECT s.product, MIN(t.signal_close_utc)
        FROM `transactions` AS t
        JOIN signals AS s ON s.id = t.signal_id
        WHERE t.id IN ({_placeholders(transaction_ids)})
        GROUP BY s.product
        """,
        tuple(transaction_ids),
    )
    tracker = TransactionTracker()
    for product, earliest_close in cursor.fetchall():
        tracker.process_historical_candles(
            cursor, product, earliest_close.replace(tzinfo=timezone.utc)
        )


def rebuild_variants(cursor: Any, transaction_ids: Sequence[int]) -> None:
    """Usuwa i liczy od nowa warianty TP/SL naprawionych transakcji.

    Args:
        cursor: Kursor MySQL.
        transaction_ids: Niepusta lista identyfikatorów.
    """
    cursor.execute(
        "DELETE FROM transaction_variants "
        f"WHERE transaction_id IN ({_placeholders(transaction_ids)})",
        tuple(transaction_ids),
    )
    TransactionVariantService().sync_transactions(
        cursor, variant_repository.load_sources(cursor, transaction_ids)
    )


def find_signals_with_open_time(cursor: Any) -> list[int]:
    """Wyszukuje sygnały, których potencjał liczono od otwarcia świecy.

    Args:
        cursor: Kursor MySQL.

    Returns:
        Identyfikatory sygnałów long/short (także tych bez transakcji).
    """
    cursor.execute(
        """
        SELECT id, signal_parameters, source_timestamp
        FROM signals
        WHERE source_timestamp IS NOT NULL
            AND `signal` IN ('long', 'short')
        ORDER BY id
        """
    )
    signal_ids = []
    for signal_id, parameters, source_timestamp in cursor.fetchall():
        try:
            payload_time = SignalPotentialCalculator._signal_timestamp(
                parameters
            )
        except (TypeError, ValueError):
            # Bez czytelnego czasu użyto wcześniej signals.datetime, czyli
            # czasu zamknięcia świecy, więc ten sygnał był liczony dobrze.
            continue
        candle_open = datetime.fromtimestamp(
            source_timestamp, timezone.utc
        ).replace(tzinfo=None)
        if payload_time == candle_open:
            signal_ids.append(int(signal_id))
    return signal_ids


def recalculate_potentials(cursor: Any, signal_ids: Sequence[int]) -> None:
    """Liczy od nowa potencjał wskazanych sygnałów.

    Args:
        cursor: Kursor MySQL.
        signal_ids: Identyfikatory sygnałów; pusta lista nic nie robi.
    """
    if not signal_ids:
        return
    cursor.execute(
        "UPDATE signal_potention SET potential_calculated = FALSE "
        f"WHERE signal_id IN ({_placeholders(signal_ids)})",
        tuple(signal_ids),
    )
    SignalPotentialCalculator().update_pending(cursor, signal_ids=signal_ids)


def run_repair(connection: Any, execute: bool) -> RepairReport:
    """Wykonuje całą naprawę w jednej transakcji bazy danych.

    Próba (``execute=False``) liczy wszystko tak samo, a na końcu wycofuje
    zmiany, dzięki czemu raport pokazuje dokładny skutek naprawy.

    Args:
        connection: Połączenie MySQL z wyłączonym autocommit.
        execute: Czy zapisać zmiany.

    Returns:
        Raport przed i po.

    Raises:
        mysql.connector.Error: Gdy baza odrzuci zapytanie.
        ValueError: Gdy dane transakcji lub świec są błędne.
    """
    cursor = connection.cursor()
    try:
        transaction_ids = find_affected_transaction_ids(cursor)
        report = RepairReport()
        if transaction_ids:
            before = load_states(cursor, transaction_ids)
            move_entry_to_candle_close(cursor, transaction_ids)
            replay_transactions(cursor, transaction_ids)
            rebuild_variants(cursor, transaction_ids)
            report = build_report(
                before, load_states(cursor, transaction_ids)
            )
        signal_ids = find_signals_with_open_time(cursor)
        recalculate_potentials(cursor, signal_ids)
        report.recalculated_potentials = len(signal_ids)
        if execute:
            connection.commit()
        else:
            connection.rollback()
        return report
    except (mysql.connector.Error, ValueError):
        # Połowiczna naprawa mieszałaby stare i nowe wyniki w raportach.
        connection.rollback()
        raise
    finally:
        cursor.close()


def _connect() -> Any:
    """Łączy z bazą według zmiennych środowiskowych MYSQL_*."""
    return mysql.connector.connect(
        host=os.environ["MYSQL_HOST"],
        port=int(os.environ.get("MYSQL_PORT", "3306")),
        user=os.environ["MYSQL_USER"],
        password=os.environ["MYSQL_PASSWORD"],
        database=os.environ["MYSQL_DATABASE"],
        charset="utf8mb4",
    )


def main(argv: Sequence[str] | None = None) -> int:
    """Punkt wejścia: domyślnie próba, z --execute zapisuje naprawę.

    Args:
        argv: Argumenty wiersza poleceń (domyślnie z systemu).

    Returns:
        Kod wyjścia 0 po udanym przebiegu.
    """
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--execute", action="store_true", help="zapisz naprawę")
    arguments = parser.parse_args(argv)
    connection = _connect()
    try:
        report = run_repair(connection, arguments.execute)
    finally:
        connection.close()
    # Front
    print(format_report(report, arguments.execute))
    return 0


if __name__ == "__main__":
    sys.exit(main())

"""Koryguje spread potencjałów sygnałów 5231–5278 na podstawie transakcji.

Uruchamiaj z katalogu API albo z kontenera:

    python signal_spread_migration.py
    python signal_spread_migration.py --execute

Pierwsze polecenie tylko raportuje dane. Drugie archiwizuje pierwotne spready,
aktualizuje jednoznaczne rekordy i przelicza potencjały w jednej transakcji.
"""

# Backend
from __future__ import annotations

import argparse
import os
from dataclasses import dataclass
from decimal import Decimal, ROUND_HALF_UP
from typing import Any, Sequence

import mysql.connector

from signal_potential_calculator import SignalPotentialCalculator

FIRST_SIGNAL_ID = 5231
LAST_SIGNAL_ID = 5278
MIGRATION_KEY = "signals_5231_5278_actual_spread_v1"
BACKUP_TABLE = "signal_potential_spread_migration_backup"
REPORT_METRIC_COLUMNS = (
    "saldo_10aggr_candles",
    "saldo_20_aggr_candles",
    "average_saldo_20_minutes",
    "best_candle_20_minute",
    "100zl_deal_20",
    "best_candle_60_minute",
    "saldo_60_aggr_candles",
    "average_saldo_60_minutes",
    "100zl_deal_60",
)
DISPLAY_METRIC_COLUMNS = (
    "saldo_20_aggr_candles",
    "average_saldo_20_minutes",
    "100zl_deal_20",
    "saldo_60_aggr_candles",
    "average_saldo_60_minutes",
    "100zl_deal_60",
)
SPREAD_QUANTUM = Decimal("0.00001")


@dataclass(frozen=True)
class SignalSpreadData:
    """Przechowuje stan spreadu i wyników jednego sygnału.

    Attributes:
        signal_id: Identyfikator z tabeli ``signals``.
        product: Symbol instrumentu sygnału.
        potential_id: Wewnętrzny identyfikator wiersza potencjału.
        potential_signal_id: Klucz obcy potencjału wskazujący sygnał.
        fixed_spread: Obecny spread stały albo ``None``.
        potential_calculated: Czy zapisano już wyniki potencjału.
        transaction_count: Liczba powiązanych transakcji.
        transactions_with_spread: Liczba transakcji z dostępnym spreadem.
        distinct_transaction_spreads: Liczba unikalnych wartości transakcji.
        minimum_transaction_spread: Najmniejszy spread transakcji.
        maximum_transaction_spread: Największy spread transakcji.
        transaction_ids: Identyfikatory powiązanych transakcji.
        metrics: Wybrane zapisane wyniki potencjału.
    """

    signal_id: int
    product: str
    potential_id: int | None
    potential_signal_id: int | None
    fixed_spread: Decimal | None
    potential_calculated: bool
    transaction_count: int
    transactions_with_spread: int
    distinct_transaction_spreads: int
    minimum_transaction_spread: Decimal | None
    maximum_transaction_spread: Decimal | None
    transaction_ids: tuple[int, ...]
    metrics: dict[str, Any]

    @property
    def actual_spread(self) -> Decimal | None:
        """Zwraca spread tylko wtedy, gdy wszystkie transakcje są zgodne."""
        if (
            self.transaction_count == 0
            or self.transactions_with_spread != self.transaction_count
            or self.distinct_transaction_spreads != 1
            or self.minimum_transaction_spread != self.maximum_transaction_spread
        ):
            return None
        return self.minimum_transaction_spread


@dataclass(frozen=True)
class MigrationDecision:
    """Opisuje czy spread sygnału można bezpiecznie skorygować.

    Attributes:
        data: Dane źródłowe sygnału i jego transakcji.
        replacement_spread: Nowy spread albo ``None``, gdy należy pominąć.
        status: Czytelny powód wykonania albo pominięcia.
    """

    data: SignalSpreadData
    replacement_spread: Decimal | None
    status: str

    @property
    def should_update(self) -> bool:
        """Czy rekord ma spread dostępny i różniący się od wartości obecnej."""
        return (
            self.replacement_spread is not None
            and self.data.fixed_spread is not None
            and self.replacement_spread != self.data.fixed_spread
        )


def _quoted_columns(alias: str, column_names: Sequence[str]) -> str:
    """Buduje listę nazw kolumn pochodzących ze stałych skryptu.

    Args:
        alias: Alias tabeli w zapytaniu SQL.
        column_names: Nazwy kolumn zapisane w kodzie migracji.

    Returns:
        Lista kolumn gotowa do wstawienia do zapytania.
    """
    return ", ".join(f"{alias}.`{column_name}`" for column_name in column_names)


def verify_database_schema(cursor: Any) -> None:
    """Sprawdza klucze obce, unikalność i silnik tabel przed odczytem danych.

    Raises:
        RuntimeError: Gdy rzeczywisty schemat nie odpowiada relacjom migracji.
    """
    cursor.execute(
        """
        SELECT TABLE_NAME, COLUMN_NAME, REFERENCED_TABLE_NAME,
               REFERENCED_COLUMN_NAME
        FROM information_schema.KEY_COLUMN_USAGE
        WHERE TABLE_SCHEMA = DATABASE()
          AND TABLE_NAME IN ('signal_potention', 'transactions')
          AND REFERENCED_TABLE_NAME IS NOT NULL
        """
    )
    foreign_keys = {
        (table, column, referenced_table, referenced_column)
        for table, column, referenced_table, referenced_column
        in cursor.fetchall()
    }
    expected_foreign_keys = {
        ("signal_potention", "signal_id", "signals", "id"),
        ("transactions", "signal_id", "signals", "id"),
    }
    if not expected_foreign_keys.issubset(foreign_keys):
        raise RuntimeError(
            "Rzeczywiste klucze obce nie potwierdzają relacji "
            "signal_potention.signal_id i transactions.signal_id -> signals.id."
        )

    cursor.execute(
        """
        SELECT INDEX_NAME
        FROM information_schema.STATISTICS
        WHERE TABLE_SCHEMA = DATABASE()
          AND TABLE_NAME = 'signal_potention'
          AND COLUMN_NAME = 'signal_id'
          AND NON_UNIQUE = 0
        """
    )
    if not cursor.fetchall():
        raise RuntimeError(
            "signal_potention.signal_id nie ma unikalnego indeksu; "
            "migracja nie może zakładać jednego potencjału na sygnał."
        )

    cursor.execute(
        """
        SELECT TABLE_NAME, ENGINE
        FROM information_schema.TABLES
        WHERE TABLE_SCHEMA = DATABASE()
          AND TABLE_NAME IN (
              'signals', 'signal_potention', 'transactions',
              'transaction_variants', 'candles_IBKR'
          )
        """
    )
    engines = dict(cursor.fetchall())
    required_tables = {
        "signals",
        "signal_potention",
        "transactions",
        "transaction_variants",
        "candles_IBKR",
    }
    if not required_tables.issubset(engines):
        raise RuntimeError(
            "Brakuje tabel potrzebnych do migracji lub weryfikacji wyników."
        )
    if engines["signal_potention"] != "InnoDB":
        raise RuntimeError(
            "signal_potention nie używa InnoDB, więc aktualizacja i "
            "przeliczenie nie mogą zostać objęte transakcją."
        )


def load_signal_data(cursor: Any) -> list[SignalSpreadData]:
    """Pobiera wszystkie sygnały zakresu oraz agregaty ich transakcji.

    Args:
        cursor: Kursor MySQL w bieżącym połączeniu.

    Returns:
        Dane sygnałów z przedziału 5231–5278 w kolejności rosnącej.

    Raises:
        mysql.connector.Error: Gdy baza odrzuci zapytanie.
    """
    cursor.execute(
        f"""
        SELECT s.id, s.product, p.id, p.signal_id, p.average_spread,
               p.potential_calculated,
               {_quoted_columns("p", REPORT_METRIC_COLUMNS)}
        FROM signals AS s
        LEFT JOIN signal_potention AS p ON p.signal_id = s.id
        WHERE s.id BETWEEN %s AND %s
        ORDER BY s.id
        """,
        (FIRST_SIGNAL_ID, LAST_SIGNAL_ID),
    )
    signal_rows = cursor.fetchall()

    cursor.execute(
        """
        SELECT t.signal_id, COUNT(*), COUNT(t.true_spread),
               COUNT(DISTINCT t.true_spread), MIN(t.true_spread),
               MAX(t.true_spread), GROUP_CONCAT(t.id ORDER BY t.id)
        FROM transactions AS t
        JOIN signals AS s ON s.id = t.signal_id
        WHERE s.id BETWEEN %s AND %s
        GROUP BY t.signal_id
        ORDER BY t.signal_id
        """,
        (FIRST_SIGNAL_ID, LAST_SIGNAL_ID),
    )
    transaction_rows = {
        int(row[0]): row[1:]
        for row in cursor.fetchall()
    }

    results: list[SignalSpreadData] = []
    for row in signal_rows:
        (
            signal_id,
            product,
            potential_id,
            potential_signal_id,
            fixed_spread,
            potential_calculated,
            *metric_values,
        ) = row
        transaction_summary = transaction_rows.get(int(signal_id))
        if transaction_summary is None:
            transaction_count = 0
            transactions_with_spread = 0
            distinct_transaction_spreads = 0
            minimum_transaction_spread = None
            maximum_transaction_spread = None
            transaction_ids: tuple[int, ...] = ()
        else:
            (
                transaction_count,
                transactions_with_spread,
                distinct_transaction_spreads,
                minimum_transaction_spread,
                maximum_transaction_spread,
                transaction_ids_text,
            ) = transaction_summary
            transaction_ids = tuple(
                int(value)
                for value in (transaction_ids_text or "").split(",")
                if value
            )
        results.append(
            SignalSpreadData(
                signal_id=int(signal_id),
                product=product,
                potential_id=(
                    int(potential_id) if potential_id is not None else None
                ),
                potential_signal_id=(
                    int(potential_signal_id)
                    if potential_signal_id is not None
                    else None
                ),
                fixed_spread=fixed_spread,
                potential_calculated=bool(potential_calculated),
                transaction_count=int(transaction_count),
                transactions_with_spread=int(transactions_with_spread),
                distinct_transaction_spreads=int(distinct_transaction_spreads),
                minimum_transaction_spread=minimum_transaction_spread,
                maximum_transaction_spread=maximum_transaction_spread,
                transaction_ids=transaction_ids,
                metrics=dict(zip(REPORT_METRIC_COLUMNS, metric_values)),
            )
        )
    return results


def classify_signal(data: SignalSpreadData) -> MigrationDecision:
    """Wyznacza cel tylko na podstawie kompletnego i zgodnego spreada transakcji.

    Args:
        data: Odczytane dane sygnału, potencjału i powiązanych transakcji.

    Returns:
        Decyzję z docelową wartością albo powodem pominięcia sygnału.
    """
    if data.potential_signal_id is None:
        return MigrationDecision(data, None, "POMINIĘTO: brak signal_potention")
    if data.transaction_count == 0:
        return MigrationDecision(data, None, "POMINIĘTO: brak transakcji")
    if data.fixed_spread is None:
        return MigrationDecision(data, None, "POMINIĘTO: brak spreada stałego")
    actual_spread = data.actual_spread
    if actual_spread is None:
        return MigrationDecision(
            data, None, "POMINIĘTO: spread transakcji jest niejednoznaczny"
        )
    if not actual_spread.is_finite() or actual_spread < 0:
        return MigrationDecision(
            data, None, "POMINIĘTO: spread transakcji jest nieprawidłowy"
        )

    replacement_spread = actual_spread.quantize(
        SPREAD_QUANTUM, rounding=ROUND_HALF_UP
    )
    if data.fixed_spread == replacement_spread:
        return MigrationDecision(data, replacement_spread, "JUŻ ZGODNY")
    if data.transaction_count > 1:
        status = (
            "DO ZMIANY: spread zgodny we wszystkich "
            f"{data.transaction_count} transakcjach"
        )
    else:
        status = "DO ZMIANY"
    return MigrationDecision(data, replacement_spread, status)


def ensure_backup_table(cursor: Any) -> None:
    """Tworzy archiwum pierwotnych wartości; rekordy są trwałe po migracji.

    Args:
        cursor: Kursor MySQL poza transakcją aktualizacji danych.

    Raises:
        mysql.connector.Error: Gdy tabela archiwum nie może zostać utworzona.
    """
    cursor.execute(
        f"""
        CREATE TABLE IF NOT EXISTS `{BACKUP_TABLE}` (
            migration_key VARCHAR(64) NOT NULL,
            signal_id BIGINT UNSIGNED NOT NULL,
            potential_id BIGINT UNSIGNED NOT NULL,
            product VARCHAR(32) NOT NULL,
            original_average_spread DECIMAL(20, 5) NOT NULL,
            replacement_average_spread DECIMAL(20, 5) NOT NULL,
            captured_at_utc DATETIME(6) NOT NULL DEFAULT CURRENT_TIMESTAMP(6),
            PRIMARY KEY (migration_key, signal_id),
            INDEX idx_signal_potential_spread_backup_signal (signal_id)
        ) ENGINE=InnoDB
        """
    )


def lock_migration_scope(cursor: Any) -> None:
    """Blokuje sygnały, potencjały, transakcje i warianty w zakresie migracji.

    Args:
        cursor: Kursor MySQL w otwartej transakcji.

    Raises:
        mysql.connector.Error: Gdy nie można zablokować danych.
    """
    cursor.execute(
        """
        SELECT id FROM signals
        WHERE id BETWEEN %s AND %s
        ORDER BY id
        FOR UPDATE
        """,
        (FIRST_SIGNAL_ID, LAST_SIGNAL_ID),
    )
    cursor.fetchall()
    cursor.execute(
        """
        SELECT p.signal_id
        FROM signal_potention AS p
        JOIN signals AS s ON s.id = p.signal_id
        WHERE s.id BETWEEN %s AND %s
        ORDER BY p.signal_id
        FOR UPDATE
        """,
        (FIRST_SIGNAL_ID, LAST_SIGNAL_ID),
    )
    cursor.fetchall()
    cursor.execute(
        """
        SELECT t.id
        FROM transactions AS t
        JOIN signals AS s ON s.id = t.signal_id
        WHERE s.id BETWEEN %s AND %s
        ORDER BY t.id
        FOR UPDATE
        """,
        (FIRST_SIGNAL_ID, LAST_SIGNAL_ID),
    )
    cursor.fetchall()
    cursor.execute(
        """
        SELECT v.id
        FROM transaction_variants AS v
        JOIN transactions AS t ON t.id = v.transaction_id
        JOIN signals AS s ON s.id = t.signal_id
        WHERE s.id BETWEEN %s AND %s
        ORDER BY v.id
        FOR UPDATE
        """,
        (FIRST_SIGNAL_ID, LAST_SIGNAL_ID),
    )
    cursor.fetchall()


def load_transaction_snapshots(cursor: Any) -> tuple[list[Any], list[Any]]:
    """Pobiera transakcje i warianty, aby potwierdzić ich niezmienność.

    Args:
        cursor: Kursor MySQL w bieżącym połączeniu.

    Returns:
        Parę pełnych zestawów wierszy transakcji i wariantów z zakresu.

    Raises:
        mysql.connector.Error: Gdy baza odrzuci zapytanie.
    """
    cursor.execute(
        """
        SELECT t.*
        FROM transactions AS t
        JOIN signals AS s ON s.id = t.signal_id
        WHERE s.id BETWEEN %s AND %s
        ORDER BY t.id
        """,
        (FIRST_SIGNAL_ID, LAST_SIGNAL_ID),
    )
    transactions = cursor.fetchall()
    cursor.execute(
        """
        SELECT v.*
        FROM transaction_variants AS v
        JOIN transactions AS t ON t.id = v.transaction_id
        JOIN signals AS s ON s.id = t.signal_id
        WHERE s.id BETWEEN %s AND %s
        ORDER BY v.id
        """,
        (FIRST_SIGNAL_ID, LAST_SIGNAL_ID),
    )
    variants = cursor.fetchall()
    return transactions, variants


def apply_migration(connection: Any, cursor: Any) -> tuple[
    list[MigrationDecision], dict[int, SignalSpreadData], int, int
]:
    """Archiwizuje spread, aktualizuje rekordy i przelicza potencjały atomowo.

    Args:
        connection: Połączenie MySQL z wyłączonym autocommit.
        cursor: Kursor należący do tego połączenia.

    Returns:
        Decyzje dla pełnego zakresu, dane po migracji, liczbę aktualizacji
        oraz liczbę zarchiwizowanych wartości.

    Raises:
        RuntimeError: Gdy dane zmieniły się podczas migracji lub przeliczenie
            nie objęło wszystkich wybranych sygnałów.
        mysql.connector.Error: Gdy baza odrzuci zapytanie lub zapis.
    """
    ensure_backup_table(cursor)
    connection.commit()
    connection.start_transaction()
    try:
        lock_migration_scope(cursor)
        before = load_signal_data(cursor)
        decisions = [classify_signal(data) for data in before]
        changed_decisions = [
            decision for decision in decisions if decision.should_update
        ]
        transaction_snapshot_before = load_transaction_snapshots(cursor)
        target_signal_ids = [
            decision.data.signal_id for decision in changed_decisions
        ]

        for decision in changed_decisions:
            data = decision.data
            if (
                data.fixed_spread is None
                or data.potential_id is None
                or data.potential_signal_id != data.signal_id
                or decision.replacement_spread is None
            ):
                raise RuntimeError(
                    f"Sygnał {data.signal_id} nie ma poprawnego powiązania "
                    "z rekordem signal_potention."
                )
            cursor.execute(
                f"""
                INSERT IGNORE INTO `{BACKUP_TABLE}` (
                    migration_key, signal_id, potential_id, product,
                    original_average_spread, replacement_average_spread
                ) VALUES (%s, %s, %s, %s, %s, %s)
                """,
                (
                    MIGRATION_KEY,
                    data.signal_id,
                    data.potential_id,
                    data.product,
                    data.fixed_spread,
                    decision.replacement_spread,
                ),
            )
            cursor.execute(
                """
                UPDATE signal_potention
                SET average_spread = %s, potential_calculated = FALSE
                WHERE signal_id = %s AND average_spread = %s
                """,
                (
                    decision.replacement_spread,
                    data.signal_id,
                    data.fixed_spread,
                ),
            )
            if cursor.rowcount != 1:
                raise RuntimeError(
                    f"Sygnał {data.signal_id}: spread zmienił się równolegle; "
                    "cała transakcja zostanie wycofana."
                )

        if target_signal_ids:
            SignalPotentialCalculator().update_pending(
                cursor, signal_ids=target_signal_ids
            )

        after = load_signal_data(cursor)
        after_by_id = {data.signal_id: data for data in after}
        for decision in changed_decisions:
            recalculated = after_by_id.get(decision.data.signal_id)
            if (
                recalculated is None
                or not recalculated.potential_calculated
                or recalculated.fixed_spread != decision.replacement_spread
            ):
                raise RuntimeError(
                    f"Sygnał {decision.data.signal_id}: potencjał nie został "
                    "ponownie obliczony; cała transakcja zostanie wycofana."
                )

        transaction_snapshot_after = load_transaction_snapshots(cursor)
        if transaction_snapshot_after != transaction_snapshot_before:
            raise RuntimeError(
                "Transakcje lub warianty TP/SL zmieniły się podczas migracji; "
                "cała transakcja zostanie wycofana."
            )

        cursor.execute(
            f"""
            SELECT COUNT(*)
            FROM `{BACKUP_TABLE}`
            WHERE migration_key = %s
              AND signal_id NOT BETWEEN %s AND %s
            """,
            (MIGRATION_KEY, FIRST_SIGNAL_ID, LAST_SIGNAL_ID),
        )
        if int(cursor.fetchone()[0]) != 0:
            raise RuntimeError(
                "Archiwum zawiera sygnał spoza zakresu; "
                "cała transakcja zostanie wycofana."
            )

        backup_count = 0
        if target_signal_ids:
            placeholders = ", ".join(["%s"] * len(target_signal_ids))
            cursor.execute(
                f"""
                SELECT COUNT(*)
                FROM `{BACKUP_TABLE}`
                WHERE migration_key = %s
                  AND signal_id IN ({placeholders})
                """,
                (MIGRATION_KEY, *target_signal_ids),
            )
            backup_count = int(cursor.fetchone()[0])
            if backup_count != len(target_signal_ids):
                raise RuntimeError(
                    "Nie wszystkie pierwotne spready trafiły do archiwum; "
                    "cała transakcja zostanie wycofana."
                )

        connection.commit()
        return decisions, after_by_id, len(changed_decisions), backup_count
    finally:
        if connection.in_transaction:
            connection.rollback()


def format_value(value: Any) -> str:
    """Zamienia liczbę lub brak wartości na czytelny zapis raportu.

    Args:
        value: Wartość liczbowa albo ``None``.

    Returns:
        Tekst wartości lub ``NULL``.
    """
    return "NULL" if value is None else str(value)


def format_change(before: Any, after: Any) -> str:
    """Pokazuje wartość pochodną przed migracją i po przeliczeniu.

    Args:
        before: Wartość przed migracją.
        after: Wartość po wykonaniu migracji.

    Returns:
        Para wartości w formacie ``przed -> po``.
    """
    return f"{format_value(before)} -> {format_value(after)}"


def print_report(
    decisions: Sequence[MigrationDecision],
    after_by_id: dict[int, SignalSpreadData],
    *,
    executed: bool,
    updated_count: int,
    backup_count: int,
) -> None:
    """Wypisuje pełny raport dla wszystkich sygnałów objętych zakresem.

    Args:
        decisions: Wynik kwalifikacji każdego sygnału.
        after_by_id: Stan potencjału po wykonaniu lub przed dry-run.
        executed: Czy baza została zmieniona.
        updated_count: Liczba zaktualizowanych rekordów potencjału.
        backup_count: Liczba zarchiwizowanych pierwotnych spreadów.
    """
    print(
        "Tryb: wykonanie" if executed else "Tryb: dry-run (bez zapisu do bazy)"
    )
    print(
        "ID | instrument | transakcje (ID) | spread staly przed | "
        "spread rzeczywisty | spread staly po | saldo20 przed -> po | "
        "srednia20 przed -> po | 100zl20 przed -> po | "
        "saldo60 przed -> po | srednia60 przed -> po | "
        "100zl60 przed -> po | obsluga"
    )
    for decision in decisions:
        data = decision.data
        after = after_by_id.get(data.signal_id, data)
        fixed_spread_after = after.fixed_spread
        if not executed and decision.should_update:
            fixed_spread_after = decision.replacement_spread
        if executed and decision.should_update:
            status = "PRZELICZONO"
            if data.transaction_count > 1:
                status += f"; zgodne {data.transaction_count} transakcje"
        else:
            status = decision.status
        values = [
            format_change(
                data.metrics.get(column_name),
                after.metrics.get(column_name),
            )
            for column_name in DISPLAY_METRIC_COLUMNS
        ]
        actual_display = (
            format_value(data.actual_spread)
            if data.actual_spread is not None
            else (
                "brak"
                if data.transaction_count == 0
                else (
                    f"niejednoznaczny "
                    f"{format_value(data.minimum_transaction_spread)}.."
                    f"{format_value(data.maximum_transaction_spread)}"
                )
            )
        )
        transaction_ids_display = ",".join(
            str(transaction_id) for transaction_id in data.transaction_ids
        ) or "-"
        print(
            f"{data.signal_id} | {data.product} | "
            f"{data.transaction_count} ({transaction_ids_display}) | "
            f"{format_value(data.fixed_spread)} | {actual_display} | "
            f"{format_value(fixed_spread_after)} | "
            + " | ".join(values)
            + f" | {status}"
        )

    changed = sum(decision.should_update for decision in decisions)
    already_matched = sum(
        decision.status == "JUŻ ZGODNY" for decision in decisions
    )
    without_transactions = sum(
        decision.data.transaction_count == 0 for decision in decisions
    )
    ambiguous = sum(
        decision.data.transaction_count > 0
        and decision.data.actual_spread is None
        for decision in decisions
    )
    recalculated_count = sum(
        decision.should_update
        and decision.data.metrics != after_by_id.get(
            decision.data.signal_id, decision.data
        ).metrics
        for decision in decisions
    )
    print(
        "Podsumowanie: "
        f"{len(decisions)} sygnalow; {changed} jednoznacznych zmian; "
        f"{already_matched} juz zgodnych; "
        f"{without_transactions} bez transakcji; "
        f"{ambiguous} niejednoznacznych; "
        f"{updated_count} zaktualizowanych; "
        f"{recalculated_count} z widoczna zmiana wynikow potencjalu; "
        f"{backup_count} archiwalnych wartosci spreadu."
    )
    if executed:
        print(
            "Transakcje i warianty TP/SL: bez zmian; ich wyniki korzystaja "
            "z transactions.true_spread, a nie signal_potention.average_spread."
        )
        print(
            "Archiwum: "
            f"{BACKUP_TABLE}, migration_key={MIGRATION_KEY}."
        )


def connect() -> Any:
    """Łączy się z bazą według tych samych zmiennych MYSQL_* co API.

    Returns:
        Otwarte połączenie MySQL.

    Raises:
        KeyError: Gdy brakuje wymaganej zmiennej środowiskowej.
        mysql.connector.Error: Gdy nie można połączyć się z bazą.
    """
    return mysql.connector.connect(
        host=os.environ["MYSQL_HOST"],
        port=int(os.environ.get("MYSQL_PORT", "3306")),
        user=os.environ["MYSQL_USER"],
        password=os.environ["MYSQL_PASSWORD"],
        database=os.environ["MYSQL_DATABASE"],
        charset="utf8mb4",
    )


def main(argv: Sequence[str] | None = None) -> int:
    """Uruchamia raport kontrolny albo zatwierdzoną migrację danych.

    Args:
        argv: Opcjonalne argumenty wiersza poleceń, głównie do testów.

    Returns:
        Kod zakończenia równy zero po poprawnym wykonaniu.

    Raises:
        KeyError: Gdy nie skonfigurowano wymaganych zmiennych MYSQL_*.
        mysql.connector.Error: Gdy baza odrzuci odczyt lub zapis.
        RuntimeError: Gdy walidacja danych lub migracji się nie powiedzie.
    """
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument(
        "--execute",
        action="store_true",
        help="zarchiwizuj spready, zaktualizuj i przelicz dane",
    )
    arguments = parser.parse_args(argv)
    connection = connect()
    cursor = connection.cursor()
    try:
        verify_database_schema(cursor)
        if arguments.execute:
            decisions, after_by_id, updated_count, backup_count = apply_migration(
                connection, cursor
            )
        else:
            decisions = [
                classify_signal(data) for data in load_signal_data(cursor)
            ]
            after_by_id = {
                decision.data.signal_id: decision.data
                for decision in decisions
            }
            updated_count = 0
            backup_count = 0
        print_report(
            decisions,
            after_by_id,
            executed=arguments.execute,
            updated_count=updated_count,
            backup_count=backup_count,
        )
    finally:
        cursor.close()
        connection.close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

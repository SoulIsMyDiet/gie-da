"""Jednorazowe (i bezpieczne do powtórzenia) przeliczenie wariantów TP/SL historii.

Użycie (z katalogu z modułami API, zmienne MYSQL_* jak w aplikacji):

    python transaction_variant_backfill.py            # tylko raport (dry-run)
    python transaction_variant_backfill.py --execute  # faktyczne przeliczenie
    python transaction_variant_backfill.py --execute --retry-failed

Skrypt nie zmienia tabeli `transactions`, zapisuje wyłącznie do
`transaction_variants`, a pary (transakcja, wariant) są unikalne, więc
ponowne uruchomienie nie tworzy duplikatów ani nie nadpisuje wyników
ostatecznych.
"""

# Backend
from __future__ import annotations

import argparse
import logging
import os
import sys
import time
from dataclasses import dataclass, field
from typing import Any, Sequence

import mysql.connector

import transaction_variant_repository as repository
from transaction_variant_definitions import ALTERNATIVE_VARIANT_KEYS
from transaction_variant_service import SyncStats, TransactionVariantService

logger = logging.getLogger(__name__)

DEFAULT_BATCH_SIZE = 200
DEFAULT_PAUSE_SECONDS = 0.2
# Krótki limit oczekiwania na blokadę, aby skrypt nigdy nie wstrzymywał aplikacji.
LOCK_WAIT_TIMEOUT_SECONDS = 5


@dataclass
class DryRunReport:
    """Podsumowanie stanu bazy przed przeliczeniem historii."""

    total_transactions: int = 0
    transactions_to_process: int = 0
    existing_variant_rows: int = 0
    estimated_new_records: int = 0
    awaiting: int = 0
    canceled: int = 0
    active: int = 0
    missing_open_time: int = 0
    invalid_levels: int = 0
    without_candles: int = 0
    candle_rows_by_product: dict[str, int] = field(default_factory=dict)
    transactions_by_product: dict[str, int] = field(default_factory=dict)

    @property
    def lacking_data(self) -> int:
        """Górna granica liczby transakcji bez kompletu danych (kategorie mogą się nakładać)."""
        return self.missing_open_time + self.invalid_levels + self.without_candles


def build_dry_run_report(cursor: Any) -> DryRunReport:
    """Zbiera liczby potrzebne do oceny przeliczenia (bez żadnych zapisów).

    Args:
        cursor: Kursor MySQL.

    Returns:
        Raport z liczbami transakcji, braków danych i szacunkiem nowych rekordów.

    Raises:
        mysql.connector.Error: Gdy zapytanie się nie powiedzie.
    """
    report = DryRunReport()
    cursor.execute("SELECT COUNT(*) FROM `transactions`")
    report.total_transactions = int(cursor.fetchone()[0])

    cursor.execute("SHOW TABLES LIKE 'transaction_variants'")
    variants_table_exists = cursor.fetchone() is not None
    per_transaction = len(ALTERNATIVE_VARIANT_KEYS)
    if variants_table_exists:
        cursor.execute("SELECT COUNT(*) FROM transaction_variants")
        report.existing_variant_rows = int(cursor.fetchone()[0])
        cursor.execute(
            """
            SELECT COUNT(*) FROM `transactions` AS t
            WHERE (SELECT COUNT(*) FROM transaction_variants AS v
                   WHERE v.transaction_id = t.id) < %s
            """,
            (per_transaction,),
        )
        report.transactions_to_process = int(cursor.fetchone()[0])
    else:
        report.transactions_to_process = report.total_transactions
    report.estimated_new_records = max(
        0, report.total_transactions * per_transaction - report.existing_variant_rows
    )

    cursor.execute(
        """
        SELECT t.transaction_status, COUNT(*),
               SUM(t.transaction_status IN ('in progress', 'closed')
                   AND t.opened_at_utc IS NULL),
               SUM(NOT (
                   (t.ai_decision_status = 'long'
                       AND t.take_profit_price > t.open_price
                       AND t.stop_loss_price < t.open_price)
                   OR (t.ai_decision_status = 'short'
                       AND t.take_profit_price < t.open_price
                       AND t.stop_loss_price > t.open_price)
               ))
        FROM `transactions` AS t
        GROUP BY t.transaction_status
        """
    )
    for status, count, missing_open, invalid in cursor.fetchall():
        if status == "awaiting":
            report.awaiting += int(count)
        elif status == "canceled":
            report.canceled += int(count)
        else:
            report.active += int(count)
        report.missing_open_time += int(missing_open or 0)
        report.invalid_levels += int(invalid or 0)

    cursor.execute(
        """
        SELECT s.product, COUNT(*),
               SUM(t.transaction_status IN ('in progress', 'closed')
                   AND NOT EXISTS (
                       SELECT 1 FROM candles_IBKR AS c
                       WHERE c.symbol = s.product
                   ))
        FROM `transactions` AS t
        JOIN signals AS s ON s.id = t.signal_id
        GROUP BY s.product
        """
    )
    for product, count, no_candles in cursor.fetchall():
        report.transactions_by_product[product] = int(count)
        report.without_candles += int(no_candles or 0)
    cursor.execute("SELECT symbol, COUNT(*) FROM candles_IBKR GROUP BY symbol")
    report.candle_rows_by_product = {
        symbol: int(count) for symbol, count in cursor.fetchall()
    }
    return report


def format_dry_run_report(report: DryRunReport) -> str:
    """Zamienia raport na czytelny tekst po polsku."""
    lines = [
        "=== Raport przed przeliczeniem wariantów TP/SL (dry-run) ===",
        f"Wszystkie transakcje:                    {report.total_transactions}",
        f"Transakcje do przeliczenia:              {report.transactions_to_process}",
        f"Istniejące rekordy wariantów:            {report.existing_variant_rows}",
        f"Szacowana liczba nowych rekordów:        {report.estimated_new_records}",
        f"Transakcje oczekujące (awaiting):        {report.awaiting}",
        f"Transakcje anulowane (canceled):         {report.canceled}",
        f"Transakcje otwarte/zamknięte:            {report.active}",
        "Transakcje bez kompletu danych (ich warianty dostaną status no_data):",
        f"  - bez czasu otwarcia:                  {report.missing_open_time}",
        f"  - błędne poziomy TP/SL względem wejścia: {report.invalid_levels}",
        f"  - brak świec instrumentu:              {report.without_candles}",
        "Transakcje wg instrumentu / świece M1 w bazie:",
    ]
    for product in sorted(report.transactions_by_product):
        lines.append(
            f"  - {product}: {report.transactions_by_product[product]} transakcji, "
            f"{report.candle_rows_by_product.get(product, 0)} świec"
        )
    lines.append(
        "Uwaga (wydajność): dla każdej porcji pobierane są świece od "
        "najwcześniejszego otwarcia w porcji; przeliczenie działa w małych "
        "porcjach z krótkimi pauzami i krótkim limitem blokad."
    )
    return "\n".join(lines)


def run_backfill(
    connection: Any,
    batch_size: int = DEFAULT_BATCH_SIZE,
    pause_seconds: float = DEFAULT_PAUSE_SECONDS,
    retry_failed: bool = False,
    service: TransactionVariantService | None = None,
) -> SyncStats:
    """Przelicza warianty historii w porcjach, z commitem po każdej porcji.

    Błąd jednej porcji (np. blokada wiersza przez aplikację) jest logowany,
    porcja wycofywana, a przeliczanie idzie dalej: dzięki temu skrypt nie
    zatrzymuje się na pojedynczym problemie i nie blokuje działania aplikacji.
    Pominiętą porcję uzupełni ponowne uruchomienie.

    Args:
        connection: Otwarte połączenie MySQL (autocommit wyłączony).
        batch_size: Liczba transakcji w jednej porcji.
        pause_seconds: Pauza między porcjami (oddech dla aplikacji).
        retry_failed: Czy ponawiać warianty error/candle_gap/no_candles.
        service: Serwis wariantów (do podmiany w testach).

    Returns:
        Zsumowane liczniki z całego przebiegu.
    """
    service = service or TransactionVariantService()
    total = SyncStats()
    last_id = 0
    cursor = connection.cursor()
    try:
        cursor.execute(
            f"SET SESSION innodb_lock_wait_timeout = {LOCK_WAIT_TIMEOUT_SECONDS}"
        )
        repository.ensure_schema(cursor)
        connection.commit()
        while True:
            ids = repository.list_transaction_ids_needing_work(
                cursor, last_id, batch_size, retry_failed
            )
            if not ids:
                break
            last_id = ids[-1]
            try:
                stats = service.backfill_batch(cursor, ids, retry_failed)
                connection.commit()
            except (mysql.connector.Error, ValueError):
                connection.rollback()
                logger.exception(
                    "Porcja transakcji %s–%s pominięta; uruchom skrypt ponownie.",
                    ids[0],
                    ids[-1],
                )
                total.failed += len(ids)
                continue
            total.transactions += stats.transactions
            total.saved += stats.saved
            total.skipped += stats.skipped
            for status, count in stats.by_status.items():
                total.by_status[status] = total.by_status.get(status, 0) + count
            logger.info(
                "Przetworzono do transakcji %s (zapisano %s).", last_id, total.saved
            )
            if pause_seconds > 0:
                time.sleep(pause_seconds)
    finally:
        cursor.close()
    return total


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
    """Punkt wejścia skryptu: domyślnie raport, z --execute przelicza dane."""
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--execute", action="store_true", help="wykonaj przeliczenie")
    parser.add_argument(
        "--retry-failed",
        action="store_true",
        help="ponów warianty ze statusem error, candle_gap i no_candles",
    )
    parser.add_argument("--batch-size", type=int, default=DEFAULT_BATCH_SIZE)
    parser.add_argument("--pause", type=float, default=DEFAULT_PAUSE_SECONDS)
    arguments = parser.parse_args(argv)
    if arguments.batch_size < 1:
        parser.error("--batch-size musi być dodatni")
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(message)s")

    connection = _connect()
    try:
        if not arguments.execute:
            cursor = connection.cursor()
            try:
                print(format_dry_run_report(build_dry_run_report(cursor)))
            finally:
                cursor.close()
            print("\nTo był tylko raport. Dodaj --execute, aby przeliczyć warianty.")
            return 0
        stats = run_backfill(
            connection, arguments.batch_size, arguments.pause, arguments.retry_failed
        )
        print(
            f"Gotowe: transakcji {stats.transactions}, zapisano {stats.saved}, "
            f"pominięto {stats.skipped}, transakcje w porcjach z błędem {stats.failed}."
        )
        print("Wyniki wg statusu:", dict(sorted(stats.by_status.items())))
        return 1 if stats.failed else 0
    finally:
        connection.close()


if __name__ == "__main__":
    sys.exit(main())

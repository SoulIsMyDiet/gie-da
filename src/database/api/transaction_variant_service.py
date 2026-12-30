"""Tworzenie i odświeżanie wariantów TP/SL bez blokowania zapisu transakcji."""

# Backend
from __future__ import annotations

import logging
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Any, Callable, Sequence

import transaction_variant_repository as repository
from signal_candle_source import CandleSource
from transaction_tracker import TransactionTracker
from transaction_variant_definitions import (
    ALTERNATIVE_VARIANTS,
    VariantDefinition,
)
from transaction_variant_simulator import (
    RETRIABLE_REASONS,
    STATUS_AWAITING,
    STATUS_ERROR,
    STATUS_IN_PROGRESS,
    STATUS_NO_DATA,
    MarketCandle,
    SourceTransaction,
    VariantResult,
    as_utc_naive,
    scan_start_utc,
    simulate_variant,
)

logger = logging.getLogger(__name__)

_SAVEPOINT = "transaction_variants_sync"


@dataclass
class SyncStats:
    """Liczniki jednego przebiegu synchronizacji wariantów."""

    transactions: int = 0
    saved: int = 0
    skipped: int = 0
    failed: int = 0
    by_status: dict[str, int] = field(default_factory=dict)

    def count_status(self, status: str) -> None:
        """Zwiększa licznik zapisanych wyników o podany status."""
        self.by_status[status] = self.by_status.get(status, 0) + 1


class TransactionVariantService:
    """Liczy warianty alternatywne za pomocą istniejących reguł symulacji."""

    def __init__(
        self, variants: Sequence[VariantDefinition] = ALTERNATIVE_VARIANTS
    ) -> None:
        """Zapamiętuje listę wariantów, które mają być tworzone."""
        self._variants = tuple(variants)

    def sync_new_transactions_safely(
        self, cursor: Any, transaction_ids: Sequence[int]
    ) -> SyncStats:
        """Tworzy cztery warianty dla nowych transakcji i nigdy nie rzuca.

        Wyjątki są tu celowo połykane: brak wariantów nie może zablokować
        zapisu oryginalnej transakcji. Błąd trafia do logu i do rekordów ze
        statusem error, a skrypt przeliczania ponowi obliczenia.

        Args:
            cursor: Kursor MySQL w bieżącej transakcji bazy.
            transaction_ids: Identyfikatory właśnie zapisanych transakcji.

        Returns:
            Liczniki przebiegu (failed > 0, jeśli wystąpił błąd).
        """
        ids = list(transaction_ids)
        return self._guarded(
            cursor,
            lambda: self.sync_transactions(
                cursor, repository.load_sources(cursor, ids)
            ),
            ids,
        )

    def sync_open_variants_safely(
        self, cursor: Any, symbols: Sequence[str]
    ) -> SyncStats:
        """Odświeża warianty czekające na nowe świece i nigdy nie rzuca.

        Wyjątki są połykane z tego samego powodu: zapis świec i aktualizacja
        oryginalnych transakcji mają pierwszeństwo przed wariantami.

        Args:
            cursor: Kursor MySQL w bieżącej transakcji bazy.
            symbols: Symbole instrumentów z zapisanych świec.

        Returns:
            Liczniki przebiegu.
        """
        names = list(symbols)
        return self._guarded(
            cursor,
            lambda: self.sync_transactions(
                cursor, repository.load_sources_with_open_variants(cursor, names)
            ),
            None,
        )

    def _guarded(
        self,
        cursor: Any,
        action: Callable[[], SyncStats],
        transaction_ids: list[int] | None,
    ) -> SyncStats:
        """Wykonuje akcję w SAVEPOINT; przy błędzie cofa tylko jej zmiany."""
        try:
            cursor.execute(f"SAVEPOINT {_SAVEPOINT}")
        except Exception:  # noqa: BLE001 - patrz docstring metod publicznych
            logger.exception("Nie udało się utworzyć punktu zapisu wariantów.")
            return SyncStats(failed=1)
        try:
            return action()
        except Exception as error:  # noqa: BLE001 - błąd wariantów nie blokuje zapisu
            logger.exception("Nie udało się policzyć wariantów TP/SL.")
            try:
                cursor.execute(f"ROLLBACK TO SAVEPOINT {_SAVEPOINT}")
                if transaction_ids:
                    self._record_errors(cursor, transaction_ids, str(error))
            except Exception:  # noqa: BLE001
                logger.exception("Nie udało się zapisać błędu obliczeń wariantów.")
            return SyncStats(failed=1)

    def _record_errors(
        self, cursor: Any, transaction_ids: Sequence[int], message: str
    ) -> None:
        """Zapisuje status error, aby późniejsze przeliczenie ponowiło obliczenia."""
        now = datetime.now(timezone.utc).replace(tzinfo=None)
        reason = f"error: {message}"[:250]
        for transaction_id in transaction_ids:
            for variant in self._variants:
                repository.save_result(
                    cursor,
                    transaction_id,
                    variant,
                    VariantResult(STATUS_ERROR, reason, None, None),
                    now,
                )

    def sync_transactions(
        self,
        cursor: Any,
        sources: Sequence[SourceTransaction],
        retry_failed: bool = False,
    ) -> SyncStats:
        """Liczy i zapisuje warianty dla podanych transakcji.

        Pomija warianty z ostatecznym wynikiem (zamknięte, anulowane, trwały
        brak danych), więc wywołanie jest bezpieczne do powtarzania i niczego
        nie nadpisuje.

        Args:
            cursor: Kursor MySQL.
            sources: Transakcje źródłowe (nie są modyfikowane).
            retry_failed: Czy ponawiać warianty ze statusem error/no_candles.

        Returns:
            Liczniki przebiegu.

        Raises:
            mysql.connector.Error: Gdy zapis do bazy się nie powiedzie.
            ValueError: Gdy dane transakcji są nie do odczytania.
        """
        stats = SyncStats(transactions=len(sources))
        if not sources:
            return stats
        existing = repository.load_existing_variants(
            cursor, [source.transaction_id for source in sources]
        )
        # Grupa = (instrument, broker), więc świece brokerów się nie mieszają.
        work: dict[
            tuple[str, str], list[tuple[SourceTransaction, VariantDefinition]]
        ] = {}
        for source in sources:
            for variant in self._variants:
                if self._needs_calculation(
                    existing.get((source.transaction_id, variant.key)),
                    retry_failed,
                ):
                    key = (source.product, source.candle_source)
                    work.setdefault(key, []).append((source, variant))
                else:
                    stats.skipped += 1

        now = datetime.now(timezone.utc).replace(tzinfo=None)
        for (product, candle_source), items in work.items():
            candles = self._load_market_data(
                cursor, product, items, CandleSource.from_value(candle_source)
            )
            for source, variant in items:
                result = simulate_variant(source, variant, candles)
                repository.save_result(
                    cursor, source.transaction_id, variant, result, now
                )
                stats.saved += 1
                stats.count_status(result.simulation_status)
        return stats

    @staticmethod
    def _needs_calculation(
        existing: tuple[str, str | None] | None, retry_failed: bool
    ) -> bool:
        """Decyduje, czy wariant wymaga (ponownej) symulacji."""
        if existing is None:
            return True
        status, reason = existing
        if status in (STATUS_AWAITING, STATUS_IN_PROGRESS):
            return True
        return retry_failed and (
            status == STATUS_ERROR
            or (status == STATUS_NO_DATA and reason in RETRIABLE_REASONS)
        )

    @staticmethod
    def _load_market_data(
        cursor: Any,
        product: str,
        items: Sequence[tuple[SourceTransaction, VariantDefinition]],
        candle_source: CandleSource = CandleSource.IBKR,
    ) -> list[MarketCandle]:
        """Pobiera raz na instrument i brokera świece potrzebne do symulacji."""
        needing_candles = [
            source
            for source, _variant in items
            if source.status in ("in progress", "closed")
            and source.opened_at_utc is not None
        ]
        if not needing_candles:
            return []
        earliest = min(scan_start_utc(source) for source in needing_candles)
        fetched = TransactionTracker(candle_source)._fetch_historical_candles(
            cursor, product, earliest
        )
        return [
            MarketCandle(as_utc_naive(candle.datetime), candle.high, candle.low)
            for candle in fetched
        ]

    def backfill_batch(
        self, cursor: Any, transaction_ids: Sequence[int], retry_failed: bool
    ) -> SyncStats:
        """Przelicza jedną porcję transakcji (używane przez skrypt historii)."""
        return self.sync_transactions(
            cursor,
            repository.load_sources(cursor, list(transaction_ids)),
            retry_failed,
        )

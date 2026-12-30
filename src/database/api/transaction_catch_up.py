"""Nadrabia zaległe transakcje po starcie aplikacji i po dosłaniu świec."""

# Backend
from __future__ import annotations

import logging
from collections.abc import Sequence
from typing import Any

import mysql.connector

from ctrader.strategy.trigger import strategy_symbol
from signal_candle_source import CandleSource
from transaction_tracker import TransactionTracker
from transaction_variant_service import TransactionVariantService

logger = logging.getLogger(__name__)


class OpenTransactionCatchUp:
    """Zamyka otwarte transakcje według świec, które już są w bazie.

    Nie uruchamia strategii, więc na starych świecach nie powstają sygnały.
    """

    def __init__(self, database_settings: dict[str, Any]) -> None:
        """Zapamiętuje ustawienia połączenia.

        Args:
            database_settings: Ustawienia MySQL aplikacji.
        """
        self._database_settings = database_settings

    def run_all(self) -> None:
        """Nadrabia transakcje wszystkich brokerów i instrumentów."""
        for source in CandleSource:
            self._run(source, None)

    def run_ctrader(self, storage_symbols: Sequence[str]) -> None:
        """Nadrabia transakcje cTrader po dosłaniu historii.

        Args:
            storage_symbols: Nazwy instrumentów z tabeli świec cTrader.
        """
        self._run(
            CandleSource.CTRADER,
            [strategy_symbol(symbol) for symbol in storage_symbols],
        )

    def _run(
        self, source: CandleSource, symbols: Sequence[str] | None
    ) -> None:
        """Wykonuje nadrabianie jednego brokera w osobnej transakcji bazy.

        Błędy są tylko zapisywane w logu: nie mogą zatrzymać startu aplikacji
        ani wątku pobierającego świece. Następna świeca ponowi próbę.

        Args:
            source: Broker świec i sygnałów.
            symbols: Instrumenty albo ``None`` (wszystkie z otwartymi pozycjami).
        """
        connection = None
        try:
            connection = mysql.connector.connect(**self._database_settings)
            cursor = connection.cursor()
            tracker = TransactionTracker(source)
            names = tracker.catch_up(cursor, symbols)
            if names:
                TransactionVariantService().sync_open_variants_safely(
                    cursor, names
                )
            connection.commit()
        except (mysql.connector.Error, ValueError):
            logger.exception(
                "Nie udało się nadrobić transakcji (%s).", source.value
            )
            if connection is not None and connection.is_connected():
                connection.rollback()
        finally:
            if connection is not None:
                connection.close()

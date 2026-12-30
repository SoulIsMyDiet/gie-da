"""Przekazuje nowe świece cTrader do strategii w osobnym wątku."""

# Backend
from __future__ import annotations

import logging
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from typing import Any

from .sounds import SignalSoundCounter

logger = logging.getLogger(__name__)

# Strategie S&P 500 znają instrument pod nazwą z IBKR.
STRATEGY_SYMBOLS = {"US500": "ES"}


def strategy_symbol(storage_symbol: str) -> str:
    """Zwraca nazwę instrumentu używaną przez strategie.

    Args:
        storage_symbol: Nazwa z tabeli świec cTrader.

    Returns:
        Nazwa znana strategiom.
    """
    return STRATEGY_SYMBOLS.get(storage_symbol, storage_symbol)


class CTraderStrategyTrigger:
    """Kolejkuje świece, aby strategie nie blokowały połączenia z cTrader."""

    def __init__(
        self,
        process_candle: Callable[[Any], int],
        sounds: SignalSoundCounter,
    ) -> None:
        """Zapamiętuje zależności i tworzy jeden wątek (kolejność świec).

        Args:
            process_candle: Uruchamia strategie i zwraca liczbę sygnałów.
            sounds: Licznik dźwięków.
        """
        self._process_candle = process_candle
        self._sounds = sounds
        self._executor = ThreadPoolExecutor(
            max_workers=1, thread_name_prefix="ctrader-strategies"
        )

    def submit(self, candles: list[Any]) -> None:
        """Dodaje świece do kolejki i od razu wraca.

        Args:
            candles: Nowe zamknięte świece jednego instrumentu.
        """
        self._executor.submit(self.process, list(candles))

    def process(self, candles: list[Any]) -> None:
        """Uruchamia strategie kolejno dla świec od najstarszej.

        Błąd jednej świecy trafia do logu i nie zatrzymuje następnych - inaczej
        jeden problem ze strategią wyłączyłby po cichu wszystkie sygnały.

        Args:
            candles: Świece do przetworzenia.
        """
        for candle in sorted(candles, key=lambda item: item.datetime):
            try:
                self._sounds.add(self._process_candle(candle))
            except Exception:  # noqa: BLE001 - patrz opis metody
                logger.exception(
                    "Błąd strategii po świecy cTrader %s (%s).",
                    candle.symbol,
                    candle.datetime.isoformat(),
                )

    def stop(self) -> None:
        """Nie przyjmuje nowych świec; trwające przetwarzanie się dokończy."""
        self._executor.shutdown(wait=False)

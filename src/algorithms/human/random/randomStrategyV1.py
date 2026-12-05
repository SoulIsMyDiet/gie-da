"""Losowa strategia wzorcowa emitująca parę przeciwstawnych sygnałów."""

from __future__ import annotations

import random
from typing import Protocol

from ..models import Candle
from .config import SIGNAL_CHANCE_DENOMINATOR


class RandomSource(Protocol):
    """Opisuje generator losujący liczbę całkowitą z podanego zakresu."""

    def randrange(self, stop: int) -> int:
        """Zwraca losową liczbę całkowitą z zakresu od zera do stop-1."""


class RandomStrategyV1:
    """Losuje raz na świecę, czy wygenerować sygnały LONG i SHORT."""

    def __init__(self, random_source: RandomSource | None = None) -> None:
        """Przygotowuje generator; parametr pozwala ustabilizować testy.

        Args:
            random_source: Opcjonalny generator zgodny z metodą randrange.
        """
        self._random_source = (
            random.Random() if random_source is None else random_source
        )

    def evaluate(self, candle: Candle) -> tuple[str, ...]:
        """Zwraca oba kierunki z prawdopodobieństwem 1/200 dla świecy.

        Args:
            candle: Zamknięta świeca podlegająca ocenie.

        Returns:
            Para LONG i SHORT albo pustą krotkę.
        """
        if self._random_source.randrange(SIGNAL_CHANCE_DENOMINATOR) == 0:
            return ("LONG", "SHORT")
        return ()

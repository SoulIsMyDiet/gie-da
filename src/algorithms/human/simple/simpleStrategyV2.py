"""Strategia wzorcowa szukająca serii dziesięciu świec z trendem OHLC."""

from __future__ import annotations

from datetime import timedelta
from typing import Sequence

from ..models import Candle
from .configV2 import REQUIRED_CANDLE_COUNT


class SimpleStrategyV2:
    """Generuje parę LONG/SHORT po dziesięciu świecach spełniających warunek."""

    def evaluate(self, candles: Sequence[Candle]) -> tuple[str, ...]:
        """Sprawdza dziesięć kolejnych świec i zwraca oba kierunki albo brak.

        Args:
            candles: Świece w kolejności rosnącej czasu.

        Returns:
            Parę LONG i SHORT, jeśli minima maleją lub maksima rosną;
            w przeciwnym razie pustą krotkę.
        """
        if len(candles) < REQUIRED_CANDLE_COUNT:
            return ()

        recent_candles = candles[-REQUIRED_CANDLE_COUNT:]
        for previous, current in zip(recent_candles, recent_candles[1:]):
            if current.timestamp - previous.timestamp != timedelta(minutes=1):
                return ()

        descending_lows = all(
            current.low <= previous.low
            for previous, current in zip(recent_candles, recent_candles[1:])
        )
        ascending_highs = all(
            current.high >= previous.high
            for previous, current in zip(recent_candles, recent_candles[1:])
        )
        if descending_lows or ascending_highs:
            return ("LONG", "SHORT")
        return ()

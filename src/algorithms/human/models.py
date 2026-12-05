"""Wspólne modele wejściowe algorytmów wzorcowych."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
import math
from typing import Mapping


@dataclass(frozen=True)
class Candle:
    """Przechowuje zweryfikowane dane jednej świecy minutowej."""

    timestamp: datetime
    open: float
    high: float
    low: float
    close: float

    @classmethod
    def from_mapping(cls, values: Mapping[str, object]) -> Candle:
        """Tworzy świecę z rekordu API i odrzuca niekompletne dane.

        Args:
            values: Rekord z czasem UTC oraz cenami OHLC.

        Returns:
            Zweryfikowana świeca.

        Raises:
            ValueError: Gdy brakuje czasu albo ceny są nieprawidłowe.
        """
        timestamp = values.get("timestamp_utc")
        if not isinstance(timestamp, datetime):
            raise ValueError("Świeca musi zawierać czas UTC jako datetime.")
        if timestamp.tzinfo is None or timestamp.utcoffset() is None:
            raise ValueError("Czas świecy musi zawierać strefę czasową.")

        try:
            prices = {
                name: float(values[name])
                for name in ("open", "high", "low", "close")
            }
        except (KeyError, TypeError, ValueError, OverflowError) as error:
            raise ValueError("Świeca musi zawierać poprawne ceny OHLC.") from error
        if not all(math.isfinite(price) for price in prices.values()):
            raise ValueError("Ceny świecy muszą być skończonymi liczbami.")
        if (
            prices["low"] > prices["high"]
            or prices["low"] > prices["open"]
            or prices["low"] > prices["close"]
            or prices["high"] < prices["open"]
            or prices["high"] < prices["close"]
        ):
            raise ValueError("Ceny OHLC świecy są niespójne.")

        return cls(timestamp=timestamp, **prices)

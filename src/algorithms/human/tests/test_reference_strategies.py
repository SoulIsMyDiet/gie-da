"""Testy jednostkowe algorytmów wzorcowych."""

from __future__ import annotations

import sys
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from human.models import Candle  # noqa: E402
from human.random.randomStrategyV1 import RandomStrategyV1  # noqa: E402
from human.simple.simpleStrategyV1 import SimpleStrategyV1  # noqa: E402
from human.simple.simpleStrategyV2 import SimpleStrategyV2  # noqa: E402


class FixedRandomSource:
    """Zwraca stałą wartość, aby testować wynik losowania bez fluktuacji."""

    def __init__(self, value: int) -> None:
        """Zapamiętuje wartość zwracaną przez generator."""
        self.value = value
        self.requested_stop = None

    def randrange(self, stop: int) -> int:
        """Zwraca ustaloną wartość i zapamiętuje wielkość zakresu."""
        self.requested_stop = stop
        return self.value


def build_candles(
    lows: list[float],
    highs: list[float],
) -> list[Candle]:
    """Buduje poprawne świece M1 do testów strategii prostej."""
    first_timestamp = datetime(2026, 12, 1, 12, 0, tzinfo=timezone.utc)
    return [
        Candle(
            timestamp=first_timestamp + timedelta(minutes=index),
            open=(low + high) / 2,
            high=high,
            low=low,
            close=(low + high) / 2,
        )
        for index, (low, high) in enumerate(zip(lows, highs))
    ]


class RandomStrategyV1Tests(unittest.TestCase):
    """Sprawdza szansę losowania i oba kierunki sygnału."""

    def test_emits_both_directions_when_draw_is_zero(self) -> None:
        random_source = FixedRandomSource(0)
        strategy = RandomStrategyV1(random_source)
        candle = build_candles([1], [2])[0]

        self.assertEqual(strategy.evaluate(candle), ("LONG", "SHORT"))
        self.assertEqual(random_source.requested_stop, 200)

    def test_emits_no_signal_for_other_draws(self) -> None:
        strategy = RandomStrategyV1(FixedRandomSource(199))
        candle = build_candles([1], [2])[0]

        self.assertEqual(strategy.evaluate(candle), ())


class SimpleStrategyV1Tests(unittest.TestCase):
    """Sprawdza serie minimów, maksimów i ciągłość świec minutowych."""

    def test_emits_both_directions_when_lows_do_not_increase(self) -> None:
        candles = build_candles(
            [6, 5, 4, 3, 2, 1],
            [8, 8, 8, 8, 8, 8],
        )

        self.assertEqual(
            SimpleStrategyV1().evaluate(candles),
            ("LONG", "SHORT"),
        )

    def test_emits_both_directions_when_highs_do_not_decrease(self) -> None:
        candles = build_candles(
            [2, 2, 2, 2, 2, 2],
            [5, 6, 7, 8, 9, 10],
        )

        self.assertEqual(
            SimpleStrategyV1().evaluate(candles),
            ("LONG", "SHORT"),
        )

    def test_requires_six_contiguous_candles_and_a_matching_pattern(self) -> None:
        strategy = SimpleStrategyV1()
        candles = build_candles(
            [2, 1, 2, 1, 2, 1],
            [10, 11, 10, 11, 10, 11],
        )

        self.assertEqual(strategy.evaluate(candles[:5]), ())
        self.assertEqual(strategy.evaluate(candles), ())
        candles[-1] = Candle(
            timestamp=candles[-1].timestamp + timedelta(minutes=1),
            open=candles[-1].open,
            high=candles[-1].high,
            low=candles[-1].low,
            close=candles[-1].close,
        )
        self.assertEqual(strategy.evaluate(candles), ())


class SimpleStrategyV2Tests(unittest.TestCase):
    """Sprawdza identyczne reguły V1 na dziesięciu świecach."""

    def test_requires_ten_candles_and_keeps_v1_trend_conditions(self) -> None:
        candles = build_candles(
            [10, 9, 8, 7, 6, 5, 4, 3, 2, 1],
            [12, 12, 12, 12, 12, 12, 12, 12, 12, 12],
        )

        self.assertEqual(SimpleStrategyV2().evaluate(candles[:9]), ())
        self.assertEqual(
            SimpleStrategyV2().evaluate(candles),
            ("LONG", "SHORT"),
        )
        self.assertEqual(
            SimpleStrategyV1().evaluate(candles[:6]),
            ("LONG", "SHORT"),
        )

    def test_emits_signals_for_nondecreasing_highs(self) -> None:
        candles = build_candles(
            [2] * 10,
            list(range(5, 15)),
        )

        self.assertEqual(
            SimpleStrategyV2().evaluate(candles),
            ("LONG", "SHORT"),
        )

    def test_rejects_nonmatching_patterns_and_candle_gaps(self) -> None:
        strategy = SimpleStrategyV2()
        candles = build_candles(
            [2, 1, 2, 1, 2, 1, 2, 1, 2, 1],
            [10, 11, 10, 11, 10, 11, 10, 11, 10, 11],
        )

        self.assertEqual(strategy.evaluate(candles), ())
        candles[-1] = Candle(
            timestamp=candles[-1].timestamp + timedelta(minutes=1),
            open=candles[-1].open,
            high=candles[-1].high,
            low=candles[-1].low,
            close=candles[-1].close,
        )
        self.assertEqual(strategy.evaluate(candles), ())


if __name__ == "__main__":
    unittest.main()

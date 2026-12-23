"""Testy obliczeń rzeczywistego poślizgu i średniej ceny wykonania."""

import sys
from decimal import Decimal
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from real_trading.execution_math import (  # noqa: E402
    calculate_slippage,
    pip_size,
    total_quantity,
    weighted_average_price,
)


def test_long_unfavorable():
    result = calculate_slippage(
        "LONG", Decimal("1.1000"), Decimal("1.1002"), "EURUSD")
    assert result.kind == "niekorzystny"
    assert result.absolute == Decimal("0.0002")
    assert result.pips == Decimal("2")
    assert round(result.percent, 4) == Decimal("0.0182")


def test_long_favorable():
    result = calculate_slippage(
        "LONG", Decimal("1.1000"), Decimal("1.0999"), "EUR/USD")
    assert result.kind == "korzystny" and result.absolute < 0


def test_short_directions():
    unfavorable = calculate_slippage(
        "SHORT", Decimal("100"), Decimal("99.5"), "GER30")
    favorable = calculate_slippage(
        "SHORT", Decimal("100"), Decimal("100.5"), "GER30")
    assert unfavorable.kind == "niekorzystny"
    assert favorable.kind == "korzystny"
    assert unfavorable.pips is None


def test_zero_slippage():
    result = calculate_slippage("LONG", Decimal("5"), Decimal("5"), "ES")
    assert result.kind == "zerowy" and result.absolute == 0


def test_missing_data_is_none_not_zero():
    assert calculate_slippage("LONG", None, Decimal("1"), "ES") is None
    assert calculate_slippage("LONG", Decimal("1"), None, "ES") is None
    assert calculate_slippage("???", Decimal("1"), Decimal("1"), "ES") is None


def test_pip_sizes_per_instrument():
    assert pip_size("EURUSD") == Decimal("0.0001")
    assert pip_size("USD/JPY") == Decimal("0.01")
    assert pip_size("XAUUSD") is None
    assert pip_size("BTC/USD") is None
    assert pip_size("GER30") is None


def test_weighted_average_for_partial_fills():
    fills = [
        {"quantity": "1000", "price": "1.1000"},
        {"quantity": "3000", "price": "1.1004"},
    ]
    assert weighted_average_price(fills) == Decimal("1.1003")
    assert total_quantity(fills) == Decimal("4000")


def test_weighted_average_without_fills():
    assert weighted_average_price([]) is None
    assert total_quantity([]) == 0

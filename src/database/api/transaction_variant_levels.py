"""Liczenie cen TP i SL wariantów na podstawie odległości od ceny wejścia."""

# Backend
from __future__ import annotations

from dataclasses import dataclass
from decimal import Decimal, ROUND_HALF_UP
from typing import Any

from transaction_variant_definitions import VariantDefinition

# Liczba miejsc po przecinku, do których zaokrąglamy ceny wariantów.
# Dla nieznanego instrumentu używamy DEFAULT_PRICE_DECIMALS.
PRICE_DECIMALS_BY_PRODUCT: dict[str, int] = {
    "EUR/USD": 5,
    "USD/MXN": 5,
    "USD/JPY": 3,
    "GER30": 2,
    "ES": 2,
    "XAU/USD": 2,
    "BTC/USD": 2,
}
DEFAULT_PRICE_DECIMALS = 5

_HUNDRED = Decimal(100)


@dataclass(frozen=True)
class VariantLevels:
    """Wynik liczenia poziomów wariantu.

    Attributes:
        take_profit_price: Nowa cena TP albo None, gdy nie da się jej policzyć.
        stop_loss_price: Nowa cena SL albo None, gdy nie da się jej policzyć.
        reason: Kod przyczyny braku poziomów albo None, gdy wszystko poprawne.
    """

    take_profit_price: Decimal | None
    stop_loss_price: Decimal | None
    reason: str | None = None


def _to_decimal(value: Any) -> Decimal | None:
    """Zamienia wartość na skończony Decimal albo zwraca None, gdy to niemożliwe."""
    if value is None:
        return None
    try:
        number = Decimal(str(value))
    except ArithmeticError:
        return None
    return number if number.is_finite() else None


def price_decimals(product: str | None, *original_prices: Any) -> int:
    """Wybiera precyzję cen: nie mniejszą niż instrumentu i cen oryginalnych.

    Args:
        product: Symbol instrumentu (np. EUR/USD).
        original_prices: Ceny oryginalnej transakcji, aby nie zgubić ich precyzji.

    Returns:
        Liczba miejsc po przecinku używana do zaokrąglania.
    """
    decimals = PRICE_DECIMALS_BY_PRODUCT.get(product or "", DEFAULT_PRICE_DECIMALS)
    for price in original_prices:
        number = _to_decimal(price)
        if number is None:
            continue
        # Baza trzyma 10 miejsc, więc końcowe zera nie niosą informacji.
        exponent = number.normalize().as_tuple().exponent
        if isinstance(exponent, int) and exponent < 0:
            decimals = max(decimals, min(-exponent, 10))
    return decimals


def calculate_variant_levels(
    direction: str,
    product: str | None,
    entry_price: Any,
    take_profit_price: Any,
    stop_loss_price: Any,
    variant: VariantDefinition,
) -> VariantLevels:
    """Liczy TP i SL wariantu przez zmianę odległości od ceny wejścia.

    Odległość to |TP − wejście| oraz |wejście − SL|. Mnożymy ją przez
    (1 + procent/100) w dokładnej arytmetyce Decimal i dopiero wynik
    końcowy zaokrąglamy do precyzji instrumentu. Cena wejścia się nie zmienia.

    Args:
        direction: Kierunek transakcji: "long" albo "short".
        product: Symbol instrumentu (do wyboru precyzji).
        entry_price: Cena wejścia transakcji.
        take_profit_price: Oryginalna cena TP.
        stop_loss_price: Oryginalna cena SL.
        variant: Definicja wariantu z procentami zmian.

    Returns:
        VariantLevels z cenami albo z kodem przyczyny (brak wiarygodnych danych):
        missing_prices, invalid_direction, invalid_levels, zero_distance.
    """
    if direction not in ("long", "short"):
        return VariantLevels(None, None, "invalid_direction")
    entry = _to_decimal(entry_price)
    take_profit = _to_decimal(take_profit_price)
    stop_loss = _to_decimal(stop_loss_price)
    if entry is None or take_profit is None or stop_loss is None:
        return VariantLevels(None, None, "missing_prices")
    if entry <= 0:
        return VariantLevels(None, None, "invalid_levels")

    # Znak +1 dla long i -1 dla short: TP leży po stronie zysku, SL po stronie straty.
    sign = Decimal(1) if direction == "long" else Decimal(-1)
    take_profit_distance = (take_profit - entry) * sign
    stop_loss_distance = (entry - stop_loss) * sign
    if take_profit_distance < 0 or stop_loss_distance < 0:
        return VariantLevels(None, None, "invalid_levels")
    if take_profit_distance == 0 or stop_loss_distance == 0:
        return VariantLevels(None, None, "zero_distance")

    new_tp_distance = take_profit_distance * (
        1 + variant.tp_change_percent / _HUNDRED
    )
    new_sl_distance = stop_loss_distance * (
        1 + variant.sl_change_percent / _HUNDRED
    )
    quantum = Decimal(1).scaleb(
        -price_decimals(product, entry_price, take_profit_price, stop_loss_price)
    )
    new_take_profit = (entry + sign * new_tp_distance).quantize(
        quantum, rounding=ROUND_HALF_UP
    )
    new_stop_loss = (entry - sign * new_sl_distance).quantize(
        quantum, rounding=ROUND_HALF_UP
    )
    # Po zaokrągleniu poziomy muszą nadal leżeć ściśle po właściwych stronach.
    if (new_take_profit - entry) * sign <= 0 or (entry - new_stop_loss) * sign <= 0:
        return VariantLevels(None, None, "invalid_levels")
    return VariantLevels(new_take_profit, new_stop_loss)

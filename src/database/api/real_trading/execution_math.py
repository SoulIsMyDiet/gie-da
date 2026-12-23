"""Obliczenia rzeczywistego wykonania zleceń LIVE (Backend).

Moduł jest czysty (bez bazy i bez sieci), dzięki czemu można go w pełni
przetestować. Brak danych jest zawsze zwracany jako ``None`` – nigdy jako 0.
"""

import re
from dataclasses import dataclass
from decimal import Decimal
from typing import Iterable, Mapping, Optional

SLIPPAGE_UNFAVORABLE = "niekorzystny"
SLIPPAGE_FAVORABLE = "korzystny"
SLIPPAGE_ZERO = "zerowy"

# Para walutowa zapisana jako XXX/YYY lub XXXYYY (np. EUR/USD, EURUSD).
_FX_PAIR = re.compile(r"^([A-Z]{3})/?([A-Z]{3})$")
# Kody walut, dla których pip ma sens; XAU, XAG i kryptowaluty są pominięte.
_FX_CURRENCIES = {
    "EUR", "USD", "GBP", "JPY", "CHF", "AUD", "NZD", "CAD", "PLN", "SEK",
    "NOK", "DKK", "CZK", "HUF", "MXN", "ZAR", "TRY", "SGD", "HKD",
}


@dataclass(frozen=True)
class SlippageResult:
    """Wynik porównania ceny planowanej z ceną wykonania.

    :param absolute: Poślizg w cenie instrumentu; dodatni = niekorzystny.
    :param percent: Poślizg w % ceny planowanej (ze znakiem jak ``absolute``).
    :param pips: Poślizg w pipsach (tylko pary walutowe), inaczej ``None``.
    :param kind: ``korzystny``, ``niekorzystny`` lub ``zerowy``.
    """

    absolute: Decimal
    percent: Decimal
    pips: Optional[Decimal]
    kind: str


def weighted_average_price(
    executions: Iterable[Mapping[str, object]],
) -> Optional[Decimal]:
    """Liczy średnią ważoną ilością cenę z listy wykonań.

    :param executions: Wykonania z kluczami ``quantity`` i ``price``.
    :return: Średnia cena lub ``None``, gdy brak wykonań o dodatniej ilości.
    """
    total_quantity = Decimal(0)
    total_value = Decimal(0)
    for execution in executions:
        quantity = Decimal(str(execution["quantity"]))
        price = Decimal(str(execution["price"]))
        if quantity <= 0:
            continue
        total_quantity += quantity
        total_value += quantity * price
    if total_quantity == 0:
        return None
    return total_value / total_quantity


def total_quantity(executions: Iterable[Mapping[str, object]]) -> Decimal:
    """Sumuje ilość z wykonań (0, gdy lista jest pusta).

    :param executions: Wykonania z kluczem ``quantity``.
    :return: Suma ilości.
    """
    return sum(
        (Decimal(str(item["quantity"])) for item in executions), Decimal(0)
    )


def pip_size(product: str) -> Optional[Decimal]:
    """Zwraca rozmiar pipsa dla pary walutowej lub ``None`` dla reszty.

    :param product: Nazwa instrumentu, np. ``EURUSD`` lub ``USD/JPY``.
    :return: 0,01 dla par z JPY, 0,0001 dla pozostałych par, inaczej ``None``.
    """
    match = _FX_PAIR.match((product or "").upper().replace(" ", ""))
    if not match:
        return None
    base, quote = match.groups()
    if base not in _FX_CURRENCIES or quote not in _FX_CURRENCIES:
        return None
    return Decimal("0.01") if "JPY" in (base, quote) else Decimal("0.0001")


def calculate_slippage(
    direction: str,
    planned_price: Optional[Decimal],
    filled_price: Optional[Decimal],
    product: str,
) -> Optional[SlippageResult]:
    """Oblicza poślizg względem planowanej ceny wejścia.

    LONG: wykonanie drożej niż plan = niekorzystne.
    SHORT: wykonanie taniej niż plan = niekorzystne.
    Spread nie jest dodawany osobno: planowana cena to Ask (LONG) lub
    Bid (SHORT), więc różnica dotyczy wyłącznie ruchu ceny po decyzji.

    :param direction: ``LONG`` lub ``SHORT`` (wielkość liter bez znaczenia).
    :param planned_price: Planowana cena wejścia albo ``None``.
    :param filled_price: Średnia cena wykonania albo ``None``.
    :param product: Nazwa instrumentu (do przeliczenia na pipsy).
    :return: Wynik lub ``None`` przy braku danych / nieznanym kierunku.
    """
    sign = {"LONG": 1, "SHORT": -1}.get((direction or "").upper())
    if sign is None or not planned_price or planned_price <= 0:
        return None
    if filled_price is None or filled_price <= 0:
        return None
    absolute = (filled_price - planned_price) * sign
    percent = absolute / planned_price * 100
    size = pip_size(product)
    pips = absolute / size if size else None
    if absolute > 0:
        kind = SLIPPAGE_UNFAVORABLE
    elif absolute < 0:
        kind = SLIPPAGE_FAVORABLE
    else:
        kind = SLIPPAGE_ZERO
    return SlippageResult(absolute, percent, pips, kind)

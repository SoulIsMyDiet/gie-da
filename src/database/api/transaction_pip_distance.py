"""Odległości TP / SL / TP-SL transakcji wyrażone w jednostkach instrumentu.

Moduł jest współdzielony przez tabelę transakcji, a w przyszłości także przez
raport PDF i eksport dla LLM, dzięki czemu wszystkie miejsca liczą te wartości
tym samym wzorem.
"""

# Backend
from __future__ import annotations

from dataclasses import dataclass
from decimal import ROUND_HALF_UP, Decimal, InvalidOperation

# Klucz kolumny raportu: jeden przycisk i jedna kolumna dla trzech wartości.
TP_SL_DISTANCE_COLUMN_KEY = "tp_sl_distance"

# Polska etykieta pozycji widoczna w tabeli i w generatorze raportów.
TP_SL_DISTANCE_LABEL = "TP / SL / TP-SL"

# Tekst pokazywany, gdy nie da się uczciwie wyliczyć wartości.
MISSING_DISTANCE_TEXT = "-"

# Separator pól w surowym wyniku SQL (nie występuje w nazwach instrumentów).
RAW_FIELD_SEPARATOR = "|"

# Surowe dane z bazy: instrument, cena wejścia, TP i SL. Brak wartości daje puste
# pole, dzięki czemu CONCAT_WS nie pomija pozycji i kolejność pól jest stała.
TP_SL_DISTANCE_RAW_SQL = (
    "CONCAT_WS('|', COALESCE(s.product, ''), "
    "COALESCE(CAST(t.open_price AS CHAR), ''), "
    "COALESCE(CAST(t.take_profit_price AS CHAR), ''), "
    "COALESCE(CAST(t.stop_loss_price AS CHAR), ''))"
)


@dataclass(frozen=True)
class PriceUnit:
    """Opisuje jednostkę, w której pokazujemy odległość cenową instrumentu.

    :param size: Wielkość jednej jednostki wyrażona w cenie instrumentu.
    :param label: Nazwa jednostki pokazywana użytkownikowi.
    """

    size: Decimal
    label: str


# Pips tylko tam, gdzie obowiązuje powszechna konwencja pipsowa (pary walutowe).
# Indeksy to punkty indeksu, a dla złota brak jednej konwencji pipsa u brokerów,
# więc podajemy bezpośrednio różnicę w dolarach zamiast mylącej nazwy "pips".
PRICE_UNITS_BY_PRODUCT: dict[str, PriceUnit] = {
    "EUR/USD": PriceUnit(Decimal("0.0001"), "pips"),
    "USD/MXN": PriceUnit(Decimal("0.0001"), "pips"),
    "USD/JPY": PriceUnit(Decimal("0.01"), "pips"),
    "GER30": PriceUnit(Decimal("1"), "pkt"),
    "ES": PriceUnit(Decimal("1"), "pkt"),
    "XAU/USD": PriceUnit(Decimal("1"), "USD"),
    "BTC/USD": PriceUnit(Decimal("1"), "USD"),
}


@dataclass(frozen=True)
class PriceDistances:
    """Trzy odległości transakcji wyrażone w jednej jednostce.

    :param take_profit: |cena wejścia - cena TP|.
    :param stop_loss: |cena wejścia - cena SL|.
    :param take_profit_to_stop_loss: |cena TP - cena SL|.
    :param unit_label: Nazwa jednostki, np. "pips".
    """

    take_profit: Decimal
    stop_loss: Decimal
    take_profit_to_stop_loss: Decimal
    unit_label: str


def _to_positive_decimal(value: object) -> Decimal | None:
    """Zamienia wartość na dodatnią, skończoną liczbę Decimal.

    :param value: Wartość z bazy lub tekst.
    :return: Liczba albo None, gdy wartość jest pusta lub nieprawidłowa.
    """
    if value is None or isinstance(value, bool):
        return None
    try:
        number = Decimal(str(value).strip())
    except (InvalidOperation, ValueError):
        return None
    if not number.is_finite() or number <= 0:
        return None
    return number


def calculate_price_distances(
    product: str | None,
    entry_price: object,
    take_profit_price: object,
    stop_loss_price: object,
) -> PriceDistances | None:
    """Liczy odległości TP, SL i TP-SL z rzeczywistych cen transakcji.

    TP-SL jest liczone z cen TP i SL, a nie jako suma dwóch pierwszych wartości,
    więc poprawnie obsługuje także poziomy po tej samej stronie ceny wejścia.

    :param product: Symbol instrumentu zgodny z ``signals.product``.
    :param entry_price: Cena wejścia.
    :param take_profit_price: Cena Take Profit.
    :param stop_loss_price: Cena Stop Loss.
    :return: Odległości albo None, gdy brakuje danych lub nieznany jest instrument.
    """
    unit = PRICE_UNITS_BY_PRODUCT.get(product or "")
    entry = _to_positive_decimal(entry_price)
    take_profit = _to_positive_decimal(take_profit_price)
    stop_loss = _to_positive_decimal(stop_loss_price)
    if unit is None or entry is None or take_profit is None or stop_loss is None:
        return None
    return PriceDistances(
        take_profit=abs(entry - take_profit) / unit.size,
        stop_loss=abs(entry - stop_loss) / unit.size,
        take_profit_to_stop_loss=abs(take_profit - stop_loss) / unit.size,
        unit_label=unit.label,
    )


def _format_distance(value: Decimal) -> str:
    """Zaokrągla do jednego miejsca po przecinku i usuwa zbędne zera.

    :param value: Odległość w jednostkach instrumentu.
    :return: Tekst, np. "20" albo "12.5".
    """
    rounded = value.quantize(Decimal("0.1"), rounding=ROUND_HALF_UP)
    text = format(rounded, "f")
    return text.rstrip("0").rstrip(".") if "." in text else text


def format_price_distances(distances: PriceDistances | None) -> str:
    """Buduje tekst komórki, np. "20 / 10 / 30 pips".

    :param distances: Wynik obliczeń albo None dla braku danych.
    :return: Tekst komórki albo "-" dla braku danych.
    """
    if distances is None:
        return MISSING_DISTANCE_TEXT
    return (
        f"{_format_distance(distances.take_profit)} / "
        f"{_format_distance(distances.stop_loss)} / "
        f"{_format_distance(distances.take_profit_to_stop_loss)} "
        f"{distances.unit_label}"
    )


def format_raw_price_distances(raw_value: str | None) -> str:
    """Zamienia surowy wynik SQL na tekst komórki raportu.

    :param raw_value: Tekst "instrument|wejście|TP|SL" z ``TP_SL_DISTANCE_RAW_SQL``.
    :return: Sformatowane odległości albo "-" dla braku lub błędu danych.
    """
    if not raw_value:
        return MISSING_DISTANCE_TEXT
    fields = raw_value.split(RAW_FIELD_SEPARATOR)
    if len(fields) != 4:
        return MISSING_DISTANCE_TEXT
    product, entry_price, take_profit_price, stop_loss_price = fields
    return format_price_distances(
        calculate_price_distances(
            product, entry_price, take_profit_price, stop_loss_price
        )
    )

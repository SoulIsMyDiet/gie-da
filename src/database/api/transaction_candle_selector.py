"""Wybiera z bazy świece, które rozstrzygają los otwartej transakcji."""

# Backend
from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from decimal import Decimal
from typing import Any

from signal_candle_source import CandleSource

# Czas lokalny świecy nigdy nie różni się od UTC o więcej niż dobę. Ten zapas
# pozwala bazie użyć indeksu i nie przeglądać całej historii instrumentu.
INDEX_SAFETY_MARGIN = timedelta(days=1)


@dataclass(frozen=True)
class TransactionCandle:
    """Przechowuje zakres cen i czas otwarcia jednej świecy M1."""

    symbol: str
    datetime: datetime
    high: Decimal
    low: Decimal


class DecisiveCandleSelector:
    """Znajduje w całej zapisanej historii świecę wejścia i świecę wyjścia.

    Dzięki temu nie ma znaczenia, czy świeca przyszła na żywo, czy została
    dosłana po przerwie - żadna nie może zostać pominięta.
    """

    def __init__(self, source: CandleSource = CandleSource.IBKR) -> None:
        """Zapamiętuje brokera, którego świece będą przeszukiwane.

        Args:
            source: Źródło świec.
        """
        self._source = source

    def select(
        self,
        cursor: Any,
        *,
        symbol: str,
        start_utc: datetime,
        status: str,
        opened_at_utc: datetime | None,
        direction: str,
        open_price: Decimal,
        signal_price: Decimal,
        stop_loss: Decimal,
        take_profit: Decimal,
    ) -> list[TransactionCandle]:
        """Zwraca świece potrzebne do aktualizacji jednej transakcji.

        Args:
            cursor: Kursor MySQL bieżącej operacji.
            symbol: Instrument transakcji.
            start_utc: Początek obliczeń transakcji (UTC bez strefy).
            status: ``awaiting`` albo ``in progress``.
            opened_at_utc: Czas otwarcia pozycji albo ``None``.
            direction: ``long`` albo ``short``.
            open_price: Cena wejścia.
            signal_price: Cena sygnału.
            stop_loss: Cena Stop Loss.
            take_profit: Cena Take Profit.

        Returns:
            Od zera do dwóch świec w kolejności czasu: wejścia i wyjścia.

        Raises:
            ValueError: Gdy kierunek jest nieznany.
            mysql.connector.Error: Gdy odczyt z bazy się nie powiedzie.
        """
        if direction == "long":
            exit_above, exit_below = take_profit, stop_loss
        elif direction == "short":
            exit_above, exit_below = stop_loss, take_profit
        else:
            raise ValueError(
                "Kierunek transakcji musi mieć wartość long albo short."
            )

        selected: list[TransactionCandle] = []
        if status == "awaiting":
            # Gdy ENTRY równa się cenie sygnału, wystarczy dowolna świeca.
            entry_candle = self._first_candle(
                cursor,
                symbol,
                start_utc,
                at_or_above=open_price if open_price > signal_price else None,
                at_or_below=open_price if open_price < signal_price else None,
            )
            if entry_candle is None:
                return []
            selected.append(entry_candle)
            exit_search_start = (
                start_utc
                if open_price == signal_price
                else entry_candle.datetime
            )
        else:
            exit_search_start = max(start_utc, opened_at_utc or start_utc)

        exit_candle = self._first_candle(
            cursor,
            symbol,
            exit_search_start,
            at_or_above=exit_above,
            at_or_below=exit_below,
        )
        if exit_candle is not None and exit_candle not in selected:
            selected.append(exit_candle)
        return selected

    def _first_candle(
        self,
        cursor: Any,
        symbol: str,
        from_utc: datetime,
        *,
        at_or_above: Decimal | None,
        at_or_below: Decimal | None,
    ) -> TransactionCandle | None:
        """Zwraca najstarszą świecę od podanego czasu, która dotknęła progu.

        Args:
            cursor: Kursor MySQL bieżącej operacji.
            symbol: Instrument świecy.
            from_utc: Najwcześniejszy czas otwarcia świecy (UTC bez strefy).
            at_or_above: Próg dla HIGH albo ``None``.
            at_or_below: Próg dla LOW albo ``None``.

        Returns:
            Świecę z czasem UTC bez strefy albo ``None``. Bez obu progów
            zwraca po prostu pierwszą świecę.

        Raises:
            mysql.connector.Error: Gdy odczyt z bazy się nie powiedzie.
        """
        price_conditions: list[str] = []
        parameters: list[Any] = [
            symbol,
            from_utc - INDEX_SAFETY_MARGIN,
            from_utc,
        ]
        if at_or_above is not None:
            price_conditions.append("high >= %s")
            parameters.append(at_or_above)
        if at_or_below is not None:
            price_conditions.append("low <= %s")
            parameters.append(at_or_below)
        price_filter = (
            f"AND ({' OR '.join(price_conditions)})" if price_conditions else ""
        )
        cursor.execute(
            f"""
            SELECT datetime, utc_offset_minutes, high, low
            FROM {self._source.table}
            WHERE symbol = %s
                AND datetime >= %s
                AND DATE_SUB(datetime, INTERVAL utc_offset_minutes MINUTE) >= %s
                {price_filter}
            ORDER BY DATE_SUB(datetime, INTERVAL utc_offset_minutes MINUTE)
            LIMIT 1
            """,
            tuple(parameters),
        )
        row = cursor.fetchone()
        if row is None:
            return None
        local_datetime, offset_minutes, high, low = row
        open_utc = (
            local_datetime.replace(
                tzinfo=timezone(timedelta(minutes=int(offset_minutes)))
            )
            .astimezone(timezone.utc)
            .replace(tzinfo=None)
        )
        return TransactionCandle(
            symbol=symbol,
            datetime=open_utc,
            high=Decimal(str(high)),
            low=Decimal(str(low)),
        )

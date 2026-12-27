"""Zapis danych cTrader do odseparowanych tabel MySQL."""

from __future__ import annotations

from collections.abc import Mapping
from datetime import datetime
from zoneinfo import ZoneInfo

import mysql.connector

from .models import CTraderCandleRecord, CTraderTickRecord

WARSAW_TIME_ZONE = ZoneInfo("Europe/Warsaw")


class CTraderMarketDataRepository:
    """Zapisuje tylko dane przekazane przez osobny adapter cTrader."""

    def __init__(self, database_settings: Mapping[str, object]) -> None:
        """Przygotowuje połączenie z tą samą bazą, bez tworzenia go przy starcie.

        Args:
            database_settings: Ustawienia MySQL przekazane przez aplikację.
        """
        self._database_settings = dict(database_settings)

    def save_candle(self, candle: CTraderCandleRecord) -> None:
        """Zapisuje lub aktualizuje jeden trendbar cTrader.

        Args:
            candle: Zweryfikowany trendbar z interwałem i czasem strefowym.

        Raises:
            mysql.connector.Error: Gdy zapis do MySQL się nie powiedzie.
        """
        local_datetime, offset_minutes = _warsaw_timestamp(candle.datetime)
        statements = (
            (
                """
                INSERT INTO products (symbol) VALUES (%s)
                ON DUPLICATE KEY UPDATE symbol = VALUES(symbol)
                """,
                (candle.symbol,),
            ),
            (
                """
                INSERT INTO candles_cTrader
                    (ctrader_account_id, ctrader_symbol_id, symbol, timeframe,
                     datetime, open, high, low, close, volume, price_basis,
                     utc_offset_minutes)
                VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
                ON DUPLICATE KEY UPDATE
                    open = VALUES(open),
                    high = VALUES(high),
                    low = VALUES(low),
                    close = VALUES(close),
                    volume = VALUES(volume)
                """,
                (
                    candle.ctrader_account_id,
                    candle.ctrader_symbol_id,
                    candle.symbol,
                    candle.timeframe,
                    local_datetime,
                    candle.open,
                    candle.high,
                    candle.low,
                    candle.close,
                    candle.volume,
                    candle.price_basis,
                    offset_minutes,
                ),
            ),
        )
        self._execute_transaction(statements)

    def save_tick(self, tick: CTraderTickRecord) -> None:
        """Zapisuje jeden tick bez tworzenia brakującej strony spreadu.

        Args:
            tick: Rzeczywista cena BID albo ASK ze źródłem i czasem rynkowym.

        Raises:
            mysql.connector.Error: Gdy zapis do MySQL się nie powiedzie.
        """
        local_datetime, offset_minutes = _warsaw_timestamp(tick.datetime)
        statements = (
            (
                """
                INSERT INTO products (symbol) VALUES (%s)
                ON DUPLICATE KEY UPDATE symbol = VALUES(symbol)
                """,
                (tick.symbol,),
            ),
            (
                """
                INSERT INTO quotes_cTrader
                    (ctrader_account_id, ctrader_symbol_id, symbol,
                     quote_datetime, quote_side, price, quote_source,
                     utc_offset_minutes)
                VALUES (%s, %s, %s, %s, %s, %s, %s, %s)
                ON DUPLICATE KEY UPDATE price = VALUES(price)
                """,
                (
                    tick.ctrader_account_id,
                    tick.ctrader_symbol_id,
                    tick.symbol,
                    local_datetime,
                    tick.side,
                    tick.price,
                    tick.source,
                    offset_minutes,
                ),
            ),
        )
        self._execute_transaction(statements)

    def _execute_transaction(
        self,
        statements: tuple[tuple[str, tuple[object, ...]], ...],
    ) -> None:
        """Zapisuje produkt i dane brokerskie atomowo oraz zwalnia zasoby.

        Args:
            statements: Parametryzowane zapytania wykonywane w jednej transakcji.

        Raises:
            mysql.connector.Error: Gdy dowolne zapytanie lub commit się nie powiedzie.
        """
        connection = mysql.connector.connect(**self._database_settings)
        cursor = None
        try:
            cursor = connection.cursor()
            for query, values in statements:
                cursor.execute(query, values)
            connection.commit()
        except mysql.connector.Error:
            connection.rollback()
            raise
        finally:
            try:
                if cursor is not None:
                    cursor.close()
            finally:
                connection.close()


def _warsaw_timestamp(timestamp: datetime) -> tuple[datetime, int]:
    """Koduje chwilę rynkową jako czas Warszawy i jej offset UTC.

    Args:
        timestamp: Świadomy strefy znacznik czasu z API cTrader.

    Returns:
        Naiwny czas Europe/Warsaw oraz offset w minutach.

    Raises:
        ValueError: Gdy przekazany czas nie ma strefy czasowej.
    """
    if timestamp.tzinfo is None or timestamp.utcoffset() is None:
        raise ValueError("Znacznik czasu cTrader musi zawierać strefę czasową.")
    local_timestamp = timestamp.astimezone(WARSAW_TIME_ZONE)
    offset = local_timestamp.utcoffset()
    if offset is None:
        raise ValueError("Nie można wyznaczyć offsetu czasu cTrader.")
    return (
        local_timestamp.replace(tzinfo=None),
        int(offset.total_seconds() // 60),
    )

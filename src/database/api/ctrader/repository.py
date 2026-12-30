"""Zapis danych cTrader do odseparowanych tabel MySQL."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from datetime import datetime, timedelta, timezone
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
        self.save_candles([candle])

    def save_candles(self, candles: Sequence[CTraderCandleRecord]) -> None:
        """Zapisuje wiele świec jedną transakcją (bez duplikatów).

        Ponowny zapis poprawia ceny, ale nie kasuje znanego spreadu ani
        informacji, że świeca była zebrana na żywo.

        Args:
            candles: Świece do zapisania; pusta lista nic nie robi.

        Raises:
            mysql.connector.Error: Gdy zapis do MySQL się nie powiedzie.
        """
        if not candles:
            return
        rows = []
        for candle in candles:
            local_datetime, offset_minutes = _warsaw_timestamp(candle.datetime)
            rows.append(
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
                    candle.environment,
                    candle.broker_name,
                    candle.acquisition_mode,
                    candle.bid,
                    candle.ask,
                )
            )
        statements = [
            (
                """
                INSERT INTO products (symbol) VALUES (%s)
                ON DUPLICATE KEY UPDATE symbol = VALUES(symbol)
                """,
                (symbol,),
            )
            for symbol in sorted({candle.symbol for candle in candles})
        ]
        insert = """
            INSERT INTO candles_cTrader
                (ctrader_account_id, ctrader_symbol_id, symbol, timeframe,
                 datetime, open, high, low, close, volume, price_basis,
                 utc_offset_minutes, environment, broker_name,
                 acquisition_mode, bid, ask)
            VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s,
                    %s, %s, %s)
            ON DUPLICATE KEY UPDATE
                open = VALUES(open),
                high = VALUES(high),
                low = VALUES(low),
                close = VALUES(close),
                volume = VALUES(volume),
                acquisition_mode = IF(
                    acquisition_mode = 'LIVE', 'LIVE', VALUES(acquisition_mode)
                ),
                bid = COALESCE(VALUES(bid), bid),
                ask = COALESCE(VALUES(ask), ask)
        """
        self._execute_transaction(tuple(statements), (insert, rows))

    def last_candle_time(self, environment: str, symbol: str) -> datetime | None:
        """Zwraca czas otwarcia najnowszej zapisanej świecy M1.

        Args:
            environment: ``demo`` albo ``live``.
            symbol: Nazwa instrumentu w tabeli.

        Returns:
            Czas UTC albo ``None``, gdy nie ma jeszcze świec.

        Raises:
            mysql.connector.Error: Gdy odczyt z MySQL się nie powiedzie.
        """
        connection = mysql.connector.connect(**self._database_settings)
        try:
            cursor = connection.cursor()
            try:
                cursor.execute(
                    """
                    SELECT datetime, utc_offset_minutes FROM candles_cTrader
                    WHERE environment = %s AND symbol = %s
                        AND timeframe = 'M1'
                    ORDER BY datetime DESC, utc_offset_minutes ASC
                    LIMIT 1
                    """,
                    (environment, symbol),
                )
                row = cursor.fetchone()
            finally:
                cursor.close()
        finally:
            connection.close()
        if row is None:
            return None
        return (row[0] - timedelta(minutes=int(row[1]))).replace(
            tzinfo=timezone.utc
        )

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
        batch: tuple[str, list[tuple[object, ...]]] | None = None,
    ) -> None:
        """Zapisuje produkt i dane brokerskie atomowo oraz zwalnia zasoby.

        Args:
            batch: Opcjonalne zapytanie i wiele wierszy (`executemany`).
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
            if batch is not None:
                cursor.executemany(batch[0], batch[1])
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

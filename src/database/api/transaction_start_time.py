"""Wspólne reguły wyznaczania początku obliczeń transakcji."""

# Backend
from __future__ import annotations

from datetime import datetime, timedelta, timezone
from decimal import Decimal
from typing import Any

from signal_candle_source import CandleSource

# Długość świecy M1: tyle upływa od jej otwarcia do zamknięcia.
CANDLE_DURATION = timedelta(minutes=1)
LEGACY_DAX40_SIGNAL_MAX_ID = 7744
DAX40_SIGNAL_PRODUCT_NAMES = ("GER30",)
INSERT_TIME_ANCHORED_PRODUCTS = frozenset({"GER30", "ES"})


def uses_insert_time_anchor(signal_id: int, product: str) -> bool:
    """Rozpoznaje nowe sygnały GER30 i ES wymagające kotwicy insert_date.

    Args:
        signal_id: Identyfikator sygnału w tabeli ``signals``.
        product: Symbol instrumentu zapisany przy sygnale.

    Returns:
        ``True`` tylko dla nowych sygnałów objętych zmianą.
    """
    return (
        product in INSERT_TIME_ANCHORED_PRODUCTS
        and signal_id > LEGACY_DAX40_SIGNAL_MAX_ID
    )


def resolve_signal_close_utc(source_timestamp: int | None) -> datetime | None:
    """Wyznacza moment zamknięcia świecy sygnałowej, czyli chwilę wejścia.

    Algorytmy zapisują w parametrach sygnału raz otwarcie, a raz zamknięcie
    świecy, dlatego jedynym pewnym źródłem jest kolumna ``source_timestamp``
    (zawsze otwarcie świecy).

    Args:
        source_timestamp: Epoka UTC otwarcia świecy źródłowej.

    Returns:
        Czas zamknięcia świecy w UTC albo ``None`` dla starych sygnałów bez
        ``source_timestamp``.

    Raises:
        ValueError: Gdy znacznik źródłowy ma nieprawidłowy format.
    """
    if source_timestamp is None:
        return None
    if (
        isinstance(source_timestamp, bool)
        or not isinstance(source_timestamp, int)
        or source_timestamp < 0
    ):
        raise ValueError("Czas otwarcia świecy musi być epoką UTC.")
    return (
        datetime.fromtimestamp(source_timestamp, timezone.utc)
        + CANDLE_DURATION
    )


def find_insert_minute_utc(
    cursor: Any,
    product: str,
    source_timestamp: int | None,
    source: CandleSource = CandleSource.IBKR,
) -> datetime | None:
    """Zwraca minutę UTC zapisu świecy źródłowej sygnału.

    Args:
        cursor: Kursor MySQL używany przez bieżącą operację.
        product: Symbol instrumentu świecy źródłowej.
        source_timestamp: Epoka UTC otwarcia świecy źródłowej.
        source: Broker, z którego świec liczony jest sygnał.

    Returns:
        Początek minuty UTC z ``insert_date`` albo ``None``, jeśli źródła
        lub czasu zapisu nie ma w bazie.

    Raises:
        ValueError: Gdy znacznik źródłowy ma nieprawidłowy format.
        mysql.connector.Error: Gdy zapytanie do bazy nie powiedzie się.
    """
    if source_timestamp is None:
        return None
    if (
        isinstance(source_timestamp, bool)
        or not isinstance(source_timestamp, int)
        or source_timestamp < 0
    ):
        raise ValueError("Czas otwarcia świecy musi być epoką UTC.")

    source_open_utc = datetime.fromtimestamp(
        source_timestamp, timezone.utc
    ).replace(tzinfo=None)
    cursor.execute(
        f"""
        SELECT UNIX_TIMESTAMP(insert_date)
        FROM {source.table}
        WHERE symbol = %s
            AND DATE_SUB(
                datetime, INTERVAL utc_offset_minutes MINUTE
            ) = %s
        """,
        (product, source_open_utc),
    )
    row = cursor.fetchone()
    if row is None or row[0] is None:
        return None

    insert_minute_epoch = int(Decimal(str(row[0]))) // 60 * 60
    return datetime.fromtimestamp(
        insert_minute_epoch, timezone.utc
    ).replace(tzinfo=None)


def market_candle_exists(
    cursor: Any,
    product: str,
    candle_open_utc: datetime,
    source: CandleSource = CandleSource.IBKR,
) -> bool:
    """Sprawdza, czy istnieje rzeczywista świeca M1 o podanym otwarciu UTC.

    Args:
        cursor: Kursor MySQL używany przez bieżącą operację.
        product: Symbol instrumentu świecy.
        candle_open_utc: Oczekiwany czas otwarcia świecy jako UTC.
        source: Broker, którego świec szukamy.

    Returns:
        ``True`` tylko wtedy, gdy baza zawiera świecę z dokładnym timestampem.

    Raises:
        mysql.connector.Error: Gdy zapytanie do bazy nie powiedzie się.
    """
    if (
        candle_open_utc.tzinfo is not None
        and candle_open_utc.utcoffset() is not None
    ):
        candle_open_utc = candle_open_utc.astimezone(timezone.utc).replace(
            tzinfo=None
        )
    cursor.execute(
        f"""
        SELECT 1
        FROM {source.table}
        WHERE symbol = %s
            AND DATE_SUB(
                datetime, INTERVAL utc_offset_minutes MINUTE
            ) = %s
        LIMIT 1
        """,
        (product, candle_open_utc),
    )
    return cursor.fetchone() is not None

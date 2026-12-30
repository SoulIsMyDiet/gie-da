"""Widok świec cTrader w tym samym kształcie co tabela IBKR.

Dzięki niemu obliczenia (salda, transakcje, historia dla strategii) używają
tych samych zapytań dla obu brokerów - zmienia się tylko nazwa źródła.
"""

# Backend
from __future__ import annotations

import mysql.connector

VIEW_NAME = "candles_cTrader_M1"


def _add_signal_symbol_column(cursor: mysql.connector.cursor.MySQLCursor) -> None:
    """Dodaje kolumnę z nazwą instrumentu używaną przy sygnałach.

    cTrader nazywa S&P 500 ``US500``, a sygnały i strategie znają go jako
    ``ES``. Kolumna wirtualna z indeksem pozwala szukać szybko po tej nazwie.

    Args:
        cursor: Kursor otwartej transakcji inicjalizacji.

    Raises:
        mysql.connector.Error: Gdy MySQL odrzuci zmianę.
    """
    cursor.execute(
        """
        SELECT COUNT(*) FROM INFORMATION_SCHEMA.COLUMNS
        WHERE TABLE_SCHEMA = DATABASE()
            AND TABLE_NAME = 'candles_cTrader'
            AND COLUMN_NAME = 'signal_symbol'
        """
    )
    row = cursor.fetchone()
    if row is None or row[0] != 0:
        return
    cursor.execute(
        """
        ALTER TABLE candles_cTrader
            ADD COLUMN signal_symbol VARCHAR(32)
                GENERATED ALWAYS AS (IF(symbol = 'US500', 'ES', symbol)) VIRTUAL,
            ADD INDEX idx_candles_ctrader_signal
                (environment, signal_symbol, timeframe, datetime,
                 utc_offset_minutes)
        """
    )


def create_signal_candle_view(
    cursor: mysql.connector.cursor.MySQLCursor, environment: str
) -> None:
    """Tworzy widok świec M1 wybranego środowiska (demo albo live).

    Args:
        cursor: Kursor otwartej transakcji inicjalizacji.
        environment: ``demo`` albo ``live``.

    Raises:
        ValueError: Gdy środowisko jest nieznane (nazwa trafia do SQL).
        mysql.connector.Error: Gdy MySQL odrzuci definicję widoku.
    """
    if environment not in ("demo", "live"):
        raise ValueError("Środowisko cTrader musi być demo albo live.")
    _add_signal_symbol_column(cursor)
    cursor.execute(
        f"""
        CREATE OR REPLACE VIEW {VIEW_NAME} AS
        SELECT signal_symbol AS symbol, datetime, utc_offset_minutes,
               open, high, low, close, volume, bid, ask, insert_date
        FROM candles_cTrader
        WHERE environment = '{environment}' AND timeframe = 'M1'
        """
    )

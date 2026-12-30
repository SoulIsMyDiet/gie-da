"""Idempotentne tworzenie tabel przeznaczonych wyłącznie dla cTrader."""

from __future__ import annotations

import mysql.connector


def _migrate_candle_source(
    cursor: mysql.connector.cursor.MySQLCursor,
) -> None:
    """Dodaje pochodzenie świecy i klucz niezależny od numeru rachunku.

    Jedna świeca to środowisko, instrument i minuta. Zmiana rachunku demo nie
    tworzy więc duplikatów. Wywołanie wielokrotne nic nie psuje.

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
            AND COLUMN_NAME = 'environment'
        """
    )
    row = cursor.fetchone()
    # Migrujemy tylko, gdy baza jednoznacznie odpowie, że kolumny jeszcze nie ma.
    if row is None or row[0] != 0:
        return
    cursor.execute(
        """
        ALTER TABLE candles_cTrader
            ADD COLUMN environment ENUM('demo', 'live') NOT NULL DEFAULT 'demo',
            ADD COLUMN broker_name VARCHAR(64) NOT NULL DEFAULT '',
            ADD COLUMN acquisition_mode ENUM('HISTORICAL', 'LIVE')
                NOT NULL DEFAULT 'HISTORICAL',
            ADD COLUMN bid DECIMAL(20, 10) NULL,
            ADD COLUMN ask DECIMAL(20, 10) NULL,
            DROP PRIMARY KEY,
            ADD PRIMARY KEY (
                environment, symbol, timeframe, datetime, utc_offset_minutes
            )
        """
    )


def initialize_schema(cursor: mysql.connector.cursor.MySQLCursor) -> None:
    """Tworzy tabele świec i ticków cTrader bez zmian w tabelach IBKR.

    Args:
        cursor: Kursor otwartej transakcji inicjalizacji lokalnego API.

    Raises:
        mysql.connector.Error: Gdy MySQL odrzuci definicję tabeli.
    """
    cursor.execute(
        """
        CREATE TABLE IF NOT EXISTS candles_cTrader (
            ctrader_account_id BIGINT UNSIGNED NOT NULL,
            ctrader_symbol_id BIGINT UNSIGNED NOT NULL,
            symbol VARCHAR(32) NOT NULL,
            timeframe VARCHAR(16) NOT NULL,
            datetime DATETIME(6) NOT NULL,
            open DECIMAL(20, 10) NOT NULL,
            high DECIMAL(20, 10) NOT NULL,
            low DECIMAL(20, 10) NOT NULL,
            close DECIMAL(20, 10) NOT NULL,
            volume DECIMAL(30, 10) NULL,
            price_basis ENUM('BID', 'ASK', 'MID', 'TRADE', 'UNKNOWN')
                NOT NULL DEFAULT 'UNKNOWN',
            utc_offset_minutes SMALLINT NOT NULL,
            insert_date TIMESTAMP(6) NULL
                DEFAULT CURRENT_TIMESTAMP(6),
            PRIMARY KEY (
                ctrader_account_id, ctrader_symbol_id, symbol, timeframe,
                datetime, utc_offset_minutes, price_basis
            ),
            INDEX idx_candles_ctrader_match
                (symbol, timeframe, datetime, utc_offset_minutes),
            CONSTRAINT fk_candles_ctrader_product
                FOREIGN KEY (symbol) REFERENCES products(symbol)
        ) ENGINE=InnoDB
        """
    )
    _migrate_candle_source(cursor)
    cursor.execute(
        """
        CREATE TABLE IF NOT EXISTS quotes_cTrader (
            ctrader_account_id BIGINT UNSIGNED NOT NULL,
            ctrader_symbol_id BIGINT UNSIGNED NOT NULL,
            symbol VARCHAR(32) NOT NULL,
            quote_datetime DATETIME(6) NOT NULL,
            quote_side ENUM('BID', 'ASK') NOT NULL,
            price DECIMAL(20, 10) NOT NULL,
            quote_source ENUM('LIVE_SPOT', 'HISTORICAL_TICK') NOT NULL,
            utc_offset_minutes SMALLINT NOT NULL,
            insert_date TIMESTAMP(6) NULL
                DEFAULT CURRENT_TIMESTAMP(6),
            PRIMARY KEY (
                ctrader_account_id, ctrader_symbol_id, symbol,
                quote_datetime, utc_offset_minutes, quote_side, quote_source
            ),
            INDEX idx_quotes_ctrader_match
                (symbol, quote_datetime, utc_offset_minutes),
            CONSTRAINT fk_quotes_ctrader_product
                FOREIGN KEY (symbol) REFERENCES products(symbol)
        ) ENGINE=InnoDB
        """
    )

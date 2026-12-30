"""Walidowane rekordy świec i pojedynczych kwotowań cTrader."""

from __future__ import annotations

from datetime import datetime
from decimal import Decimal
from typing import Literal

from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    field_validator,
    model_validator,
)


class CTraderCandleRecord(BaseModel):
    """Reprezentuje trendbar OHLCV z jawnym interwałem i podstawą cenową."""

    model_config = ConfigDict(extra="forbid")

    ctrader_account_id: int = Field(gt=0, le=9_223_372_036_854_775_807)
    ctrader_symbol_id: int = Field(gt=0, le=9_223_372_036_854_775_807)
    symbol: str = Field(min_length=1, max_length=32, pattern=r"^[A-Z0-9./_-]+$")
    timeframe: str = Field(min_length=1, max_length=16, pattern=r"^[A-Z][A-Z0-9]*$")
    datetime: datetime
    open: Decimal = Field(gt=Decimal("0"), max_digits=20, decimal_places=10)
    high: Decimal = Field(gt=Decimal("0"), max_digits=20, decimal_places=10)
    low: Decimal = Field(gt=Decimal("0"), max_digits=20, decimal_places=10)
    close: Decimal = Field(gt=Decimal("0"), max_digits=20, decimal_places=10)
    volume: Decimal | None = Field(
        default=None, ge=Decimal("0"), max_digits=30, decimal_places=10
    )
    price_basis: Literal["BID", "ASK", "MID", "TRADE", "UNKNOWN"] = "UNKNOWN"
    environment: Literal["demo", "live"] = "demo"
    broker_name: str = Field(default="", max_length=64)
    acquisition_mode: Literal["HISTORICAL", "LIVE"] = "HISTORICAL"
    # Ostatnie notowanie minuty; puste dla świec historycznych.
    bid: Decimal | None = None
    ask: Decimal | None = None

    @field_validator("datetime")
    @classmethod
    def require_timezone(cls, candle_datetime: datetime) -> datetime:
        """Wymaga strefy dla jednoznacznego czasu świecy.

        Args:
            candle_datetime: Czas przekazany przez źródło danych.

        Returns:
            Ten sam znacznik czasu po poprawnej walidacji.

        Raises:
            ValueError: Gdy znacznik czasu nie zawiera strefy.
        """
        if candle_datetime.tzinfo is None or candle_datetime.utcoffset() is None:
            raise ValueError("datetime świecy cTrader musi zawierać strefę czasową.")
        return candle_datetime

    @model_validator(mode="after")
    def validate_ohlc_range(self) -> CTraderCandleRecord:
        """Sprawdza, czy ceny OHLC mieszczą się w prawidłowym zakresie.

        Returns:
            Ten sam rekord po poprawnej walidacji.

        Raises:
            ValueError: Gdy ceny nie tworzą prawidłowego zakresu świecy.
        """
        if (
            self.high < self.open
            or self.high < self.close
            or self.low > self.open
            or self.low > self.close
            or self.low > self.high
        ):
            raise ValueError("Wartości OHLC cTrader nie tworzą prawidłowego zakresu.")
        return self


class CTraderTickRecord(BaseModel):
    """Reprezentuje pojedynczy rzeczywisty tick BID albo ASK."""

    model_config = ConfigDict(extra="forbid")

    ctrader_account_id: int = Field(gt=0, le=9_223_372_036_854_775_807)
    ctrader_symbol_id: int = Field(gt=0, le=9_223_372_036_854_775_807)
    symbol: str = Field(min_length=1, max_length=32, pattern=r"^[A-Z0-9./_-]+$")
    datetime: datetime
    side: Literal["BID", "ASK"]
    price: Decimal = Field(gt=Decimal("0"), max_digits=20, decimal_places=10)
    source: Literal["LIVE_SPOT", "HISTORICAL_TICK"]

    @field_validator("datetime")
    @classmethod
    def require_timezone(cls, quote_datetime: datetime) -> datetime:
        """Wymaga strefy dla rynkowego czasu ticka.

        Args:
            quote_datetime: Czas ticka przekazany przez źródło danych.

        Returns:
            Ten sam znacznik czasu po poprawnej walidacji.

        Raises:
            ValueError: Gdy znacznik czasu nie zawiera strefy.
        """
        if quote_datetime.tzinfo is None or quote_datetime.utcoffset() is None:
            raise ValueError("datetime ticka cTrader musi zawierać strefę czasową.")
        return quote_datetime

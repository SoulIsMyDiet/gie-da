"""Zamienia surowy trendbar cTrader na rekord świecy."""

# Backend
from __future__ import annotations

from datetime import datetime, timezone
from decimal import Decimal
from typing import Any

from ..instruments.service import CTraderInstrument
from ..models import CTraderCandleRecord
from .quotes import PRICE_SCALE

# Świeca pobrana tuż po zamknięciu liczy się jako zebrana na żywo.
LIVE_LIMIT_SECONDS = 180


def decode_trendbar(
    raw: dict[str, Any],
    instrument: CTraderInstrument,
    account_id: int,
    environment: str,
    broker_name: str,
    now_seconds: float,
) -> CTraderCandleRecord | None:
    """Buduje świecę z ceny ``low`` i przesunięć (format cTrader).

    Ceny trendbarów są cenami BID (sprawdzone z danymi tickowymi).

    Args:
        raw: Trendbar z odpowiedzi serwera.
        instrument: Dostępny instrument z liczbą miejsc po przecinku.
        account_id: Rachunek, z którego pochodzą dane.
        environment: ``demo`` albo ``live``.
        broker_name: Nazwa brokera.
        now_seconds: Bieżący czas UTC w sekundach.

    Returns:
        Rekord świecy albo ``None``, gdy świeca jeszcze się nie zamknęła.

    Raises:
        ValueError: Gdy brakuje pól lub ceny są niespójne.
    """
    try:
        minute = int(raw["utcTimestampInMinutes"])
        low = int(raw["low"])
        open_delta = int(raw.get("deltaOpen", 0))
        high_delta = int(raw.get("deltaHigh", 0))
        close_delta = int(raw.get("deltaClose", 0))
        volume = Decimal(int(raw.get("volume", 0)))
    except (KeyError, TypeError) as error:
        raise ValueError("Niepełny trendbar cTrader.") from error

    close_time = minute * 60 + 60
    if close_time > now_seconds:
        return None
    digits = 5 if instrument.digits is None else instrument.digits
    step = Decimal(1).scaleb(-digits)

    def price(value: int) -> Decimal:
        """Zamienia liczbę całkowitą cTrader na cenę instrumentu."""
        return (Decimal(value) / PRICE_SCALE).quantize(step)

    return CTraderCandleRecord(
        ctrader_account_id=account_id,
        ctrader_symbol_id=instrument.symbol_id,
        symbol=instrument.mapping.storage_symbol,
        timeframe="M1",
        datetime=datetime.fromtimestamp(minute * 60, timezone.utc),
        open=price(low + open_delta),
        high=price(low + high_delta),
        low=price(low),
        close=price(low + close_delta),
        volume=volume,
        price_basis="BID",
        environment=environment,
        broker_name=broker_name,
        acquisition_mode=(
            "LIVE"
            if now_seconds - close_time <= LIVE_LIMIT_SECONDS
            else "HISTORICAL"
        ),
    )

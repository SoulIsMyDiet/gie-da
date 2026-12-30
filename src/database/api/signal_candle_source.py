"""Źródło świec, na którym liczone są sygnały, transakcje i statystyki."""

# Backend
from __future__ import annotations

import logging
import os
from enum import Enum

from ctrader.config import CTraderConfig, CTraderConfigurationError

logger = logging.getLogger(__name__)

# Ręczne wymuszenie źródła, np. SIGNAL_CANDLE_SOURCE=IBKR (puste = automatycznie).
SOURCE_OVERRIDE_VARIABLE = "SIGNAL_CANDLE_SOURCE"
# Przez tę zmienną algorytmy (także w osobnych procesach) poznają aktywne źródło.
ACTIVE_SOURCE_VARIABLE = "SIGNAL_CANDLE_SOURCE_ACTIVE"


class CandleSource(str, Enum):
    """Broker, z którego pochodzą świece jednego obliczenia."""

    IBKR = "IBKR"
    CTRADER = "CTRADER"

    @property
    def table(self) -> str:
        """Zwraca nazwę tabeli (albo widoku) ze świecami tego brokera."""
        if self is CandleSource.CTRADER:
            return "candles_cTrader_M1"
        return "candles_IBKR"

    @classmethod
    def from_value(cls, value: object) -> "CandleSource":
        """Zamienia zapis z bazy lub środowiska na źródło.

        Args:
            value: ``IBKR``, ``CTRADER`` albo ``None`` (stary rekord = IBKR).

        Returns:
            Rozpoznane źródło świec.

        Raises:
            ValueError: Gdy wartość nie jest znanym brokerem.
        """
        if value is None or value == "":
            return cls.IBKR
        return cls(str(value).strip().upper())


def active_candle_source() -> CandleSource:
    """Zwraca źródło świec dla NOWYCH sygnałów.

    Kolejność: ręczne wymuszenie, potem cTrader (gdy ma klucze aplikacji),
    w przeciwnym razie IBKR - tak jak przed wdrożeniem cTrader.

    Returns:
        Aktywne źródło świec.

    Raises:
        ValueError: Gdy ``SIGNAL_CANDLE_SOURCE`` ma nieznaną wartość.
    """
    override = os.getenv(SOURCE_OVERRIDE_VARIABLE, "").strip()
    if override:
        return CandleSource.from_value(override)
    try:
        configured = CTraderConfig.from_environment().is_configured
    except CTraderConfigurationError as error:
        logger.error("cTrader źle skonfigurowany, liczę na IBKR: %s", error)
        return CandleSource.IBKR
    return CandleSource.CTRADER if configured else CandleSource.IBKR


def ctrader_environment() -> str:
    """Zwraca środowisko cTrader (``demo``/``live``), z którego liczymy.

    Returns:
        ``demo`` także wtedy, gdy ustawienie jest błędne.
    """
    try:
        return CTraderConfig.from_environment().environment
    except CTraderConfigurationError:
        return "demo"

"""Opis źródła „cTrader” dla widoku „Zestawienie świec”."""

# Backend
from __future__ import annotations

from .config import CTraderConfig, CTraderConfigurationError
from .instruments.mapping import INSTRUMENT_MAPPINGS


def build_comparison_source() -> dict[str, object]:
    """Tworzy wpis katalogu porównań świec IBKR z cTrader.

    Porównywane są tylko świece M1 z ustawionego środowiska (demo albo live),
    więc po przełączeniu środowiska dane się nie mieszają. Przy błędnej
    konfiguracji przyjmujemy ``demo``, aby API mogło wystartować.

    Returns:
        Wpis zgodny z katalogiem ``CANDLE_COMPARISON_SOURCES`` w ``app.py``.
    """
    try:
        environment = CTraderConfig.from_environment().environment
    except CTraderConfigurationError:
        environment = "demo"

    # Instrumenty, które w tabeli cTrader mają inną nazwę niż w IBKR.
    renamed = {
        mapping.ibkr_symbol: mapping.storage_symbol
        for mapping in INSTRUMENT_MAPPINGS
        if mapping.ibkr_symbol
        and mapping.storage_symbol
        and mapping.ibkr_symbol != mapping.storage_symbol
    }
    cases = " ".join(
        f"WHEN '{ibkr}' THEN '{ctrader}'" for ibkr, ctrader in renamed.items()
    )
    name = "cTrader"
    if renamed:
        pairs = ", ".join(f"{a} ↔ {b} CFD" for a, b in renamed.items())
        name = f"cTrader ({pairs})"

    return {
        "name": name,
        "table": "candles_cTrader",
        "has_bid_ask": True,
        # cTrader podaje liczbę ticków, a IBKR wolumen - nie porównujemy ich.
        "volume_comparable": False,
        # Obie tabele mają czas warszawski z tym samym offsetem.
        "same_time_convention": True,
        "symbol_expression": (
            f"CASE ibkr.symbol {cases} ELSE ibkr.symbol END"
            if cases
            else "ibkr.symbol"
        ),
        # Wartości pochodzą wyłącznie ze stałych i sprawdzonej konfiguracji.
        "row_filter": (
            f"comparison.environment = '{environment}' "
            "AND comparison.timeframe = 'M1'"
        ),
    }

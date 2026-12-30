"""Tabela: instrument programu (IBKR) → nazwa symbolu w cTrader.

Sprawdzone na rachunku demo IC Markets EU. Symboli nie zgadujemy po nazwie,
bo np. ``SPXUSD`` to kryptowaluta SPX6900, a nie indeks S&P 500.
"""

# Backend
from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class InstrumentMapping:
    """Powiązanie jednego instrumentu programu z cTrader.

    Attributes:
        ibkr_symbol: Nazwa używana dotąd w programie.
        storage_symbol: Nazwa zapisywana w tabelach cTrader.
        ctrader_name: Nazwa w API cTrader albo ``None``, gdy brak.
        note: Ograniczenie, o którym trzeba wiedzieć.
    """

    ibkr_symbol: str
    storage_symbol: str
    ctrader_name: str | None
    note: str = ""


INSTRUMENT_MAPPINGS: tuple[InstrumentMapping, ...] = (
    InstrumentMapping("EUR/USD", "EUR/USD", "EURUSD"),
    InstrumentMapping("USD/JPY", "USD/JPY", "USDJPY"),
    InstrumentMapping("USD/MXN", "USD/MXN", "USDMXN"),
    InstrumentMapping("XAU/USD", "XAU/USD", "XAUUSD"),
    InstrumentMapping(
        "BTC/USD", "BTC/USD", "BTCUSD", "Brak historii świec IBKR."
    ),
    InstrumentMapping("GER30", "GER30", "DE40", "CFD na indeks DAX 40."),
    InstrumentMapping(
        "ES",
        "US500",
        "US500",
        "CFD na indeks S&P 500, to nie kontrakt ES (ceny się różnią).",
    ),
    InstrumentMapping(
        "AAPL", "AAPL", None, "IC Markets EU nie udostępnia akcji w cTrader."
    ),
)

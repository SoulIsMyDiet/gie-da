"""Kontrakty oddzielające klienta cTrader od warstwy aplikacji i bazy."""

from __future__ import annotations

from collections.abc import Callable, Sequence
from datetime import datetime
from typing import Literal, Protocol

from .config import CTraderConfig
from .models import CTraderCandleRecord, CTraderTickRecord


class CTraderOpenApiError(RuntimeError):
    """Opisuje błąd transportu, autoryzacji lub odpowiedzi cTrader Open API."""


class CTraderConnection(Protocol):
    """Interfejs sesji Open API; nie zawiera implementacji sieciowej."""

    def connect(self, config: CTraderConfig) -> None:
        """Nawiązuje sesję z ustawieniami cTrader.

        Args:
            config: Ustawienia aplikacji i autoryzowanego konta.

        Returns:
            None.

        Raises:
            CTraderOpenApiError: Gdy transport albo autoryzacja się nie powiedzie.
        """
        ...

    def disconnect(self) -> None:
        """Zamyka wyłącznie sesję cTrader tej instancji.

        Returns:
            None.
        """
        ...


class CTraderMarketDataProvider(Protocol):
    """Interfejs osobnego pobierania trendbarów i notowań cTrader."""

    def fetch_historical_candles(
        self,
        symbol: str,
        timeframe: str,
        start_utc: datetime,
        end_utc: datetime,
    ) -> Sequence[CTraderCandleRecord]:
        """Pobiera historyczne OHLCV dla zakresu czasu UTC.

        Args:
            symbol: Wewnętrzny symbol produktu aplikacji.
            timeframe: Interwał cTrader, na przykład ``M1``.
            start_utc: Początek zakresu w UTC.
            end_utc: Koniec zakresu w UTC.

        Returns:
            Trendbary bez dopisywania nieudostępnionych kwotowań.

        Raises:
            CTraderOpenApiError: Gdy żądanie albo odpowiedź API zawiera błąd.
        """
        ...

    def fetch_historical_ticks(
        self,
        symbol: str,
        side: Literal["BID", "ASK"],
        start_utc: datetime,
        end_utc: datetime,
    ) -> Sequence[CTraderTickRecord]:
        """Pobiera historyczne ticki osobno dla strony BID albo ASK.

        Args:
            symbol: Wewnętrzny symbol produktu aplikacji.
            side: Strona ``BID`` albo ``ASK`` wymagana przez żądanie API.
            start_utc: Początek zakresu w UTC.
            end_utc: Koniec zakresu w UTC.

        Returns:
            Rzeczywiste ticki zwrócone przez cTrader.

        Raises:
            CTraderOpenApiError: Gdy żądanie albo odpowiedź API zawiera błąd.
        """
        ...

    def subscribe_spot_quotes(
        self,
        symbol: str,
        on_quote: Callable[[CTraderTickRecord], None],
    ) -> None:
        """Subskrybuje aktualne kwotowania i przekazuje otrzymane strony ceny.

        Args:
            symbol: Wewnętrzny symbol produktu aplikacji.
            on_quote: Odbiorca rzeczywistych ticków z czasem rynkowym.

        Raises:
            CTraderOpenApiError: Gdy subskrypcja nie może zostać ustanowiona.
        """
        ...

    def unsubscribe_spot_quotes(self, symbol: str) -> None:
        """Kończy subskrypcję kwotowań wskazanego instrumentu.

        Args:
            symbol: Wewnętrzny symbol produktu aplikacji.

        Returns:
            None.

        Raises:
            CTraderOpenApiError: Gdy API nie może zakończyć subskrypcji.
        """
        ...

"""Jedno przejście po instrumentach: pobierz brakujące świece i zapisz."""

# Backend
from __future__ import annotations

import logging
import time
from collections.abc import Callable
from datetime import datetime, timedelta, timezone

from ..instruments.service import CTraderInstrument
from ..repository import CTraderMarketDataRepository
from ..transport.client import CTraderApiClient, CTraderApiError
from .decoder import decode_trendbar
from .history import TrendbarDownloader
from .quotes import SpotQuoteBook

logger = logging.getLogger(__name__)

# Tyle dni historii pobieramy, gdy w bazie nie ma jeszcze żadnej świecy.
HISTORY_DAYS = 45
# Powtarzamy kilka ostatnich minut, aby złapać spóźnione korekty.
OVERLAP = timedelta(minutes=5)
# Po tych błędach trzeba połączyć się od nowa.
BROKEN_CONNECTION_CODES = ("CONNECTION_LOST", "TIMEOUT", "DISCONNECTED")


class CandleCollector:
    """Uzupełnia tabelę świec od ostatnio zapisanej do teraz."""

    def __init__(
        self,
        repository: CTraderMarketDataRepository,
        downloader: TrendbarDownloader | None = None,
        clock: Callable[[], float] = time.time,
        on_new_candles: Callable[[list], None] | None = None,
        on_history_saved: Callable[[list[str]], None] | None = None,
    ) -> None:
        """Zapamiętuje zależności.

        Args:
            repository: Zapis i odczyt tabel cTrader.
            downloader: Pobieranie z serwera.
            clock: Bieżący czas UTC w sekundach.
            on_new_candles: Dostaje świeżo zamknięte świece po ich zapisie.
            on_history_saved: Dostaje nazwę instrumentu, gdy zapisano nowe
                świece, które nie trafią do strategii (np. po przerwie).
        """
        self._on_new_candles = on_new_candles
        self._on_history_saved = on_history_saved
        self._repository = repository
        self._downloader = downloader or TrendbarDownloader()
        self._clock = clock

    def collect(
        self,
        client: CTraderApiClient,
        account_id: int,
        environment: str,
        broker_name: str,
        instruments: list[CTraderInstrument],
        quotes: SpotQuoteBook,
    ) -> list[str]:
        """Pobiera nowe świece wszystkich dostępnych instrumentów.

        Args:
            client: Połączenie z uwierzytelnionym rachunkiem.
            account_id: Identyfikator rachunku.
            environment: ``demo`` albo ``live``.
            broker_name: Nazwa brokera.
            instruments: Instrumenty z tabeli mapowania.
            quotes: Notowania na żywo (BID/ASK).

        Returns:
            Nazwy instrumentów z błędem; pusta lista to pełny sukces.

        Raises:
            CTraderApiError: Gdy połączenie przestało działać.
            mysql.connector.Error: Gdy baza jest niedostępna.
        """
        failed: list[str] = []
        for instrument in instruments:
            if not instrument.available:
                continue
            try:
                self._collect_instrument(
                    client, account_id, environment, broker_name,
                    instrument, quotes,
                )
            except CTraderApiError as error:
                if error.error_code in BROKEN_CONNECTION_CODES:
                    raise
                # Błąd jednego instrumentu nie zatrzymuje pozostałych.
                symbol = instrument.mapping.storage_symbol
                failed.append(symbol)
                logger.warning("Świece cTrader %s: %s", symbol, error)
        return failed

    def _collect_instrument(
        self,
        client: CTraderApiClient,
        account_id: int,
        environment: str,
        broker_name: str,
        instrument: CTraderInstrument,
        quotes: SpotQuoteBook,
    ) -> None:
        """Pobiera, dekoduje i zapisuje świece jednego instrumentu.

        Zakres zapisujemy jedną transakcją, więc przerwane pobieranie nie
        zostawia dziury w środku historii.
        """
        now = self._clock()
        symbol = instrument.mapping.storage_symbol
        last = self._repository.last_candle_time(environment, symbol)
        start = (
            last - OVERLAP
            if last is not None
            else datetime.fromtimestamp(now, timezone.utc)
            - timedelta(days=HISTORY_DAYS)
        )
        raw_bars = self._downloader.download(
            client,
            account_id,
            int(instrument.symbol_id or 0),
            int(start.timestamp() * 1000),
            int(now * 1000),
        )
        candles = []
        for raw in raw_bars:
            try:
                candle = decode_trendbar(
                    raw, instrument, account_id, environment, broker_name, now
                )
            except ValueError as error:
                logger.warning(
                    "Pominięto błędną świecę cTrader %s: %s", symbol, error
                )
                continue
            if candle is None:
                continue
            if candle.acquisition_mode == "LIVE":
                bid, ask = quotes.quote_for(
                    candle.ctrader_symbol_id,
                    int(candle.datetime.timestamp()) // 60,
                )
                candle = candle.model_copy(update={"bid": bid, "ask": ask})
            candles.append(candle)
        self._repository.save_candles(candles)
        new_candles = [
            candle for candle in candles
            if last is None or candle.datetime > last
        ]
        # Pierwsze pobranie historii (brak "last") nie tworzy sygnałów.
        fresh = []
        if self._on_new_candles is not None and last is not None:
            fresh = [
                candle for candle in new_candles
                if candle.acquisition_mode == "LIVE"
            ]
        # Dosłane świece nie tworzą sygnałów, ale muszą rozliczyć transakcje.
        if self._on_history_saved is not None and len(fresh) < len(new_candles):
            self._on_history_saved([symbol])
        if fresh:
            self._on_new_candles(fresh)

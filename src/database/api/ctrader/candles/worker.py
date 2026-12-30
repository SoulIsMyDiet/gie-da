"""Wątek w tle, który na bieżąco zbiera świece cTrader."""

# Backend
from __future__ import annotations

import logging
import threading
import time
from collections.abc import Callable

import mysql.connector

from ..auth.oauth import CTraderOAuthError
from ..auth.session_service import CTraderAuthorizationRequiredError
from ..auth.token_store import CTraderTokenStoreError
from ..config import CTraderConfig, CTraderConfigurationError
from ..instruments.service import CTraderInstrument, CTraderSymbolService
from ..transport import payload_types
from ..transport.client import CTraderApiClient, CTraderApiError
from ..transport.connector import CTraderConnector
from .collector import CandleCollector
from .quotes import SpotQuoteBook

logger = logging.getLogger(__name__)

HEARTBEAT_SECONDS = 10
# Kilka sekund po pełnej minucie serwer ma już zamkniętą świecę.
SECONDS_AFTER_MINUTE = 3
FIRST_RETRY_SECONDS = 10
LONGEST_RETRY_SECONDS = 300
WAITING_FOR_LOGIN_SECONDS = 30


class CTraderCandleWorker:
    """Utrzymuje połączenie i co minutę dopisuje zamknięte świece."""

    def __init__(
        self,
        config: CTraderConfig,
        connector: CTraderConnector,
        symbols: CTraderSymbolService,
        collector: CandleCollector,
        clock: Callable[[], float] = time.time,
    ) -> None:
        """Zapamiętuje zależności.

        Args:
            config: Ustawienia aplikacji (środowisko demo/live).
            connector: Tworzy uwierzytelnione połączenie.
            symbols: Lista instrumentów.
            collector: Pobiera i zapisuje świece.
            clock: Bieżący czas UTC w sekundach.
        """
        self._config = config
        self._connector = connector
        self._symbols = symbols
        self._collector = collector
        self._clock = clock
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None
        self.status = "Pobieranie świec jeszcze się nie rozpoczęło."

    def start(self) -> None:
        """Uruchamia wątek w tle."""
        self._thread = threading.Thread(
            target=self._run, name="ctrader-candles", daemon=True
        )
        self._thread.start()

    def stop(self) -> None:
        """Prosi wątek o zakończenie i chwilę na niego czeka."""
        self._stop.set()
        if self._thread is not None:
            self._thread.join(timeout=10)

    def _run(self) -> None:
        """Pętla połączeń; po błędzie czeka coraz dłużej i próbuje ponownie."""
        delay = FIRST_RETRY_SECONDS
        while not self._stop.is_set():
            started = self._clock()
            try:
                self._run_connection()
                continue
            except (
                CTraderAuthorizationRequiredError,
                CTraderConfigurationError,
            ) as error:
                self.status = f"Pobieranie świec czeka: {error}"
                self._stop.wait(WAITING_FOR_LOGIN_SECONDS)
                continue
            except (
                CTraderApiError,
                CTraderOAuthError,
                CTraderTokenStoreError,
                mysql.connector.Error,
            ) as error:
                self.status = f"Błąd pobierania świec: {error}"
                # Po długiej, udanej pracy zaczynamy od krótkiej przerwy.
                if self._clock() - started > LONGEST_RETRY_SECONDS:
                    delay = FIRST_RETRY_SECONDS
                logger.warning("%s Ponowienie za %s s.", self.status, delay)
            except Exception:  # noqa: BLE001 - wątek nie może zginąć po cichu
                self.status = "Nieoczekiwany błąd pobierania świec (zobacz log)."
                logger.exception(self.status)
            self._stop.wait(delay)
            delay = min(delay * 2, LONGEST_RETRY_SECONDS)

    def _run_connection(self) -> None:
        """Działa na jednym połączeniu aż do zatrzymania lub błędu.

        Raises:
            CTraderApiError: Gdy połączenie przestaje działać.
            CTraderAuthorizationRequiredError: Gdy brak logowania lub rachunku.
        """
        client, session = self._connector.account_connection()
        quotes = SpotQuoteBook()
        client.event_handler = quotes.handle_event
        with client:
            account_id = int(session.account_id or 0)
            instruments = self._symbols.instruments_for(client, account_id)
            self._subscribe(client, account_id, instruments)
            next_cycle = self._clock()
            next_heartbeat = next_cycle + HEARTBEAT_SECONDS
            while not self._stop.is_set():
                now = self._clock()
                if now >= next_heartbeat:
                    client.send_heartbeat()
                    next_heartbeat = now + HEARTBEAT_SECONDS
                if now >= next_cycle:
                    self._cycle(
                        client, account_id, session.broker_name or "",
                        instruments, quotes,
                    )
                    next_cycle = (
                        (self._clock() // 60 + 1) * 60 + SECONDS_AFTER_MINUTE
                    )
                    # Długie pobieranie historii opóźnia heartbeat.
                    next_heartbeat = self._clock()
                    continue
                client.poll(max(0.1, min(next_cycle, next_heartbeat) - now))

    def _cycle(
        self,
        client: CTraderApiClient,
        account_id: int,
        broker_name: str,
        instruments: list[CTraderInstrument],
        quotes: SpotQuoteBook,
    ) -> None:
        """Pobiera świece i aktualizuje opis stanu."""
        failed = self._collector.collect(
            client, account_id, self._config.environment, broker_name,
            instruments, quotes,
        )
        self.status = (
            "Pobieranie świec działa."
            if not failed
            else "Pobieranie świec: błędy dla " + ", ".join(failed) + "."
        )

    @staticmethod
    def _subscribe(
        client: CTraderApiClient,
        account_id: int,
        instruments: list[CTraderInstrument],
    ) -> None:
        """Włącza notowania na żywo (potrzebne do BID/ASK).

        Raises:
            CTraderApiError: Gdy serwer odmówi.
        """
        client.request(
            payload_types.SUBSCRIBE_SPOTS_REQ,
            {
                "ctidTraderAccountId": account_id,
                "symbolId": [i.symbol_id for i in instruments if i.available],
                "subscribeToSpotTimestamp": True,
            },
        )

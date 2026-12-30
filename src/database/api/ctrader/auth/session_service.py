"""Pilnuje cyklu życia sesji: logowanie, odświeżanie i wybór rachunku."""

# Backend
from __future__ import annotations

import logging
import threading
import time
from collections.abc import Callable
from dataclasses import replace

from .oauth import CTraderOAuthClient, CTraderOAuthError, CTraderTokens
from .token_store import CTraderSession, EncryptedTokenStore

logger = logging.getLogger(__name__)

# Tyle czasu od kliknięcia "Autoryzuj" przyjmujemy powrót z przeglądarki.
AUTHORIZATION_WINDOW_SECONDS = 600
# Token odświeżamy dzień przed wygaśnięciem.
REFRESH_MARGIN_SECONDS = 86400


class CTraderAuthorizationRequiredError(RuntimeError):
    """Informuje, że użytkownik musi zalogować się w przeglądarce."""


class CTraderSessionService:
    """Udostępnia aktualną sesję pozostałym częściom integracji."""

    def __init__(
        self,
        oauth: CTraderOAuthClient,
        store: EncryptedTokenStore,
        clock: Callable[[], float] = time.time,
    ) -> None:
        """Zapamiętuje zależności.

        Args:
            oauth: Klient serwera autoryzacji.
            store: Zaszyfrowany magazyn sesji.
            clock: Źródło bieżącego czasu w sekundach.
        """
        self._oauth = oauth
        self._store = store
        self._clock = clock
        self._pending_until = 0.0
        # Blokada chroni przed dwoma odświeżeniami tym samym refresh tokenem.
        self._lock = threading.RLock()

    def begin_authorization(self) -> str:
        """Otwiera okno oczekiwania na powrót z przeglądarki.

        Returns:
            Adres logowania cTrader.

        Raises:
            CTraderConfigurationError: Gdy brakuje ustawień aplikacji.
        """
        url = self._oauth.authorization_url()
        with self._lock:
            self._pending_until = self._clock() + AUTHORIZATION_WINDOW_SECONDS
        return url

    def complete_authorization(self, code: str) -> None:
        """Wymienia kod z przekierowania na tokeny i zapisuje je.

        Args:
            code: Jednorazowy kod z adresu ``/callback``.

        Raises:
            CTraderAuthorizationRequiredError: Gdy nikt nie rozpoczął logowania
                (chroni przed podsunięciem cudzego kodu przez obcą stronę).
            CTraderOAuthError: Gdy cTrader odrzuci kod.
            CTraderTokenStoreError: Gdy nie można zapisać tokenów.
        """
        with self._lock:
            if self._clock() > self._pending_until:
                raise CTraderAuthorizationRequiredError(
                    "Rozpocznij autoryzację z menu cTrader w programie."
                )
            self._pending_until = 0.0
            tokens = self._oauth.exchange_code(code)
            self._store.save(self._session_from(tokens))

    def current_session(self) -> CTraderSession | None:
        """Zwraca zapisaną sesję bez odświeżania.

        Raises:
            CTraderTokenStoreError: Gdy magazynu nie można odczytać.
        """
        with self._lock:
            return self._store.load()

    def active_session(self) -> CTraderSession:
        """Zwraca sesję z ważnym tokenem, w razie potrzeby go odświeżając.

        Returns:
            Sesję gotową do użycia w API.

        Raises:
            CTraderAuthorizationRequiredError: Gdy nie ma sesji.
            CTraderOAuthError: Gdy token wygasł i nie udało się go odświeżyć.
            CTraderTokenStoreError: Gdy magazynu nie można odczytać lub zapisać.
        """
        with self._lock:
            session = self._store.load()
            if session is None:
                raise CTraderAuthorizationRequiredError(
                    "Brak autoryzacji cTrader."
                )
            remaining = session.expires_at - self._clock()
            if remaining > REFRESH_MARGIN_SECONDS:
                return session
            try:
                tokens = self._oauth.refresh(session.refresh_token)
            except CTraderOAuthError:
                if remaining <= 0:
                    raise
                logger.warning(
                    "Nie udało się odświeżyć tokenu cTrader; "
                    "używam jeszcze ważnego."
                )
                return session
            refreshed = replace(
                session,
                access_token=tokens.access_token,
                refresh_token=tokens.refresh_token,
                expires_at=tokens.expires_at,
            )
            self._store.save(refreshed)
            return refreshed

    def select_account(
        self,
        account_id: int,
        account_login: int,
        environment: str,
        broker_name: str,
    ) -> None:
        """Zapisuje rachunek używany do pobierania danych.

        Args:
            account_id: Identyfikator ``ctidTraderAccountId``.
            account_login: Numer rachunku widoczny dla użytkownika.
            environment: ``demo`` albo ``live``.
            broker_name: Nazwa brokera zwrócona przez API.

        Raises:
            CTraderAuthorizationRequiredError: Gdy nie ma sesji.
            CTraderTokenStoreError: Gdy nie można zapisać magazynu.
        """
        with self._lock:
            session = self._store.load()
            if session is None:
                raise CTraderAuthorizationRequiredError(
                    "Brak autoryzacji cTrader."
                )
            self._store.save(
                replace(
                    session,
                    account_id=account_id,
                    account_login=account_login,
                    account_environment=environment,
                    broker_name=broker_name,
                )
            )

    @staticmethod
    def _session_from(tokens: CTraderTokens) -> CTraderSession:
        """Buduje nową sesję bez wybranego rachunku."""
        return CTraderSession(
            access_token=tokens.access_token,
            refresh_token=tokens.refresh_token,
            expires_at=tokens.expires_at,
        )

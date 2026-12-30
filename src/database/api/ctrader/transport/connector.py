"""Otwiera uwierzytelnione połączenia z cTrader."""

# Backend
from __future__ import annotations

from collections.abc import Callable

from ..auth.session_service import (
    CTraderAuthorizationRequiredError,
    CTraderSessionService,
)
from ..auth.token_store import CTraderSession
from ..config import CTraderConfig
from . import payload_types
from .client import CTraderApiClient, CTraderApiError


class CTraderAccountRequiredError(CTraderAuthorizationRequiredError):
    """Informuje, że trzeba najpierw wybrać rachunek w programie."""


class CTraderConnector:
    """Łączy się z serwerem i przechodzi kolejne kroki logowania."""

    def __init__(
        self,
        config: CTraderConfig,
        sessions: CTraderSessionService,
        client_factory: Callable[[str], CTraderApiClient] = CTraderApiClient,
    ) -> None:
        """Zapamiętuje zależności.

        Args:
            config: Ustawienia aplikacji.
            sessions: Dostęp do ważnych tokenów.
            client_factory: Tworzy połączenie dla środowiska.
        """
        self._config = config
        self._sessions = sessions
        self._client_factory = client_factory

    def application_connection(self) -> CTraderApiClient:
        """Łączy się i uwierzytelnia samą aplikację.

        Returns:
            Otwarty klient (zamyka go wywołujący).

        Raises:
            CTraderApiError: Gdy połączenie lub uwierzytelnienie się nie uda.
        """
        client = self._client_factory(self._config.environment)
        try:
            client.request(
                payload_types.APPLICATION_AUTH_REQ,
                {
                    "clientId": self._config.client_id,
                    "clientSecret": self._config.client_secret,
                },
            )
        except CTraderApiError:
            client.close()
            raise
        return client

    def account_connection(self) -> tuple[CTraderApiClient, CTraderSession]:
        """Łączy się i uwierzytelnia aplikację oraz wybrany rachunek.

        Returns:
            Otwarty klient i sesja z identyfikatorem rachunku.

        Raises:
            CTraderAccountRequiredError: Gdy nie wybrano rachunku w tym
                środowisku.
            CTraderAuthorizationRequiredError: Gdy brak autoryzacji.
            CTraderApiError: Gdy API odmówi lub jest nieosiągalne.
        """
        session = self._sessions.active_session()
        if (
            session.account_id is None
            or session.account_environment != self._config.environment
        ):
            raise CTraderAccountRequiredError(
                "Wybierz rachunek: menu cTrader → Wybierz rachunek."
            )
        client = self.application_connection()
        try:
            client.request(
                payload_types.ACCOUNT_AUTH_REQ,
                {
                    "ctidTraderAccountId": session.account_id,
                    "accessToken": session.access_token,
                },
            )
        except CTraderApiError:
            client.close()
            raise
        return client, session
